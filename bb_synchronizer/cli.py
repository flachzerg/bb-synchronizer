"""Command-line interface for course selection and synchronization."""

import argparse
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import questionary
from DrissionPage._functions.tools import port_is_using

from .blackboard import Course, ensure_logged_in, get_courses
from .browser import LOCALHOST, browser_tab, stop_browser
from .config import RuntimeConfig, default_profile, read_config, resolve_config, save_profile
from .events import Event, SyncError
from .sync import DEFAULT_ON_EXISTING, ON_EXISTING_CHOICES, Progress, download_courses, match_courses

USAGE_EXIT_CODE = 2
CANCEL_EXIT_CODE = 130
SELECT_HINT = "（↑↓ 移动，空格勾选，a 全选/取消全选，i 反选，回车确认）"
STRATEGY_LABELS = {"merge": "增量补齐", "skip": "跳过已有课程", "overwrite": "覆盖已有课程"}
EVENT_LABELS = {
    "browser": "浏览器",
    "login": "登录",
    "login_required": "等待登录",
    "warning": "警告",
    "course_started": "课程",
    "course_existing": "本地目录",
    "course_skipped": "跳过课程",
    "course_overwrite": "覆盖",
    "course_issue": "课程异常",
    "file_downloaded": "下载完成",
    "file_existing": "已存在",
    "file_failed": "未下载",
    "external_link": "外链",
}


class InteractiveUnavailableError(RuntimeError):
    """The terminal cannot display the interactive course picker."""


def log(message: str) -> None:
    """Write a progress line immediately so redirected output stays current."""
    print(message, flush=True)


def format_event(event: Event) -> str | None:
    """Render a shared event in the compact CLI progress format."""
    if event.kind == "course_finished":
        return None
    prefix = "  " if event.kind.startswith("file_") or event.kind == "external_link" else ""
    gap = "\n" if event.kind == "course_started" else ""
    return f"{gap}{prefix}[{EVENT_LABELS[event.kind]}] {event.message}"


def emit(event: Event) -> None:
    """Write an event if it has a corresponding CLI line."""
    if (line := format_event(event)) is not None:
        log(line)


def warn(message: str) -> None:
    """Write a runtime configuration warning."""
    emit(Event("warning", message))


def is_interactive() -> bool:
    """Check whether stdin advertises terminal support."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def ask(build_question: Callable[[], questionary.Question]) -> Any:
    """Run the picker and distinguish an unavailable console from Ctrl+C."""
    errors: tuple[type[Exception], ...] = (EOFError, OSError)
    if os.name == "nt":
        from prompt_toolkit.output.win32 import NoConsoleScreenBufferError

        errors += (NoConsoleScreenBufferError,)
    try:
        return build_question().unsafe_ask()
    except errors as error:
        warn(f"无法打开交互界面（{type(error).__name__}: {error}）")
        return None


def validate_selection(selected: list[str]) -> bool | str:
    """Require at least one selected course before starting a download."""
    return True if selected else "至少选择一门课程（空格勾选，a 全选）"


def select_courses(courses: Sequence[Course]) -> list[Course]:
    """Return the courses selected through the existing keyboard picker."""
    by_id = {course.id: course for course in courses}
    choices = [
        questionary.Choice(title=f"{course.id}  {course.label}", value=course.id)
        for course in courses
    ]
    selected = ask(
        lambda: questionary.checkbox(
            "选择要下载的课程",
            choices=choices,
            instruction=SELECT_HINT,
            validate=validate_selection,
        )
    )
    if selected is None:
        raise InteractiveUnavailableError("没有可用的交互终端")
    return [by_id[course_id] for course_id in selected]


def print_courses(courses: Sequence[Course]) -> None:
    """Print course codes and IDs in aligned columns with the original titles."""
    log(f"\n课程列表 · {len(courses)} 门")
    if not courses:
        return
    code_width = max(10, *(len(course.code) for course in courses))
    id_width = max(15, *(len(course.id) for course in courses))
    log(f"  {'CODE':<{code_width}}  {'BLACKBOARD ID':<{id_width}}  课程名称")
    log(f"  {'─' * code_width}  {'─' * id_width}  {'─' * 22}")
    for course in courses:
        log(f"  {course.code:<{code_width}}  {course.id:<{id_width}}  {course.title}")


def print_summary(progress: Progress, elapsed: float) -> None:
    """Print course disposition and all three file outcomes after a batch."""
    log(f"\n同步结束 · {elapsed:.1f} 秒")
    log(
        f"  课程 {progress.processed}/{progress.total} 门"
        f"  |  跳过 {progress.skipped} 门  |  内容异常 {progress.issues} 项"
    )
    log(
        f"  下载完成 {progress.downloaded} 份"
        f"  |  已存在 {progress.existing} 份  |  未下载 {progress.failed} 份"
    )


def handle_profile(args: argparse.Namespace, config: RuntimeConfig) -> None:
    """Handle the original show, list, use and init profile commands."""
    default = default_profile()
    if args.profile_cmd == "show":
        configured = read_config().get("profile")
        log("浏览器 profile")
        log(f"  当前生效  {config.profile}")
        log(f"  项目默认  {default}")
        log(f"  配置文件  {configured or '未设置'}")
        log(f"  调试端口  {config.port}")
    elif args.profile_cmd == "list":
        log(f"浏览器 profile\n  项目默认  {default}")
        candidates = default.parent / "profiles"
        if candidates.is_dir():
            for directory in sorted(candidates.iterdir()):
                if directory.is_dir():
                    log(f"  已初始化  {directory}")
    elif args.profile_cmd == "use":
        path = Path(args.path).expanduser().resolve()
        save_profile(path)
        log(f"已设置默认 profile · {path}")
    elif args.profile_cmd == "init":
        if port_is_using(LOCALHOST, config.port):
            warn(f"调试端口 {config.port} 已被占用，请先运行 stop")
            return
        path = (
            Path(args.path).expanduser().resolve()
            if args.path
            else default.parent / "profiles" / "default"
        )
        log(f"初始化浏览器 profile · {path}")
        with browser_tab(replace(config, profile=path), emit, keep_tab=True) as tab:
            ensure_logged_in(tab, emit)
        log(f'初始化完成 · 用 profile use "{path}" 设为默认')


def build_parser() -> argparse.ArgumentParser:
    """Define the legacy CLI and the local Web server entry point."""
    parser = argparse.ArgumentParser(description="Blackboard 课程课件同步")
    commands = parser.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--profile", help="临时指定浏览器 profile")
    commands.add_parser("login", parents=[common], help="打开项目 Edge 并完成登录")
    commands.add_parser("list", parents=[common], help="列出课程代码、名称和 Blackboard ID")
    download = commands.add_parser(
        "download", parents=[common], help="下载指定课程或交互选课"
    )
    download.add_argument("codes", nargs="*", help="课程代码或 ID，支持大小写不敏感的子串匹配")
    download.add_argument("--all", action="store_true", help="下载全部课程")
    download.add_argument(
        "--on-existing",
        choices=ON_EXISTING_CHOICES,
        default=DEFAULT_ON_EXISTING,
        help="merge 补齐缺失（默认），skip 跳过已有课程，overwrite 下载完整后替换旧目录",
    )
    commands.add_parser("stop", parents=[common], help="关闭项目 Edge")
    web = commands.add_parser("web", parents=[common], help="启动本机 Web 工作台")
    web.add_argument("--port", type=int, default=8840, help="本机 Web 端口（默认 8840）")
    profile = commands.add_parser("profile", help="管理浏览器登录态目录")
    profile_commands = profile.add_subparsers(dest="profile_cmd", required=True)
    profile_commands.add_parser("show", help="显示生效的 profile")
    profile_commands.add_parser("list", help="列出候选 profile")
    use_profile = profile_commands.add_parser("use", help="配置默认 profile")
    use_profile.add_argument("path", help="profile 路径")
    init_profile = profile_commands.add_parser("init", help="初始化新 profile 并登录")
    init_profile.add_argument("path", nargs="?", help="profile 路径（默认 profiles/default）")
    return parser


def run(args: argparse.Namespace, config: RuntimeConfig) -> None:
    """Execute the parsed command against the shared browser and sync modules."""
    if args.cmd == "profile":
        handle_profile(args, config)
        return
    if args.cmd == "stop":
        log("项目 Edge 已关闭" if stop_browser(config, emit) else "项目 Edge 当前未运行")
        return
    if args.cmd == "web":
        from .web import serve

        serve(config, args.port)
        return

    with browser_tab(config, emit, keep_tab=args.cmd == "login") as tab:
        ensure_logged_in(tab, emit)
        if args.cmd == "login":
            log("登录完成 · 项目 Edge 保持运行")
            return
        courses = get_courses(tab)
        if args.cmd == "list":
            print_courses(courses)
            return
        if args.all:
            selected = courses
        elif args.codes:
            selected = match_courses(courses, args.codes, emit)
        else:
            selected = select_courses(courses) if courses else []
        if not selected:
            log("没有要同步的课程")
            return
        log(f"\n开始同步 · {len(selected)} 门课程 · {STRATEGY_LABELS[args.on_existing]}")
        log(f"  下载目录  {config.output_root}")
        started = time.monotonic()
        progress = download_courses(
            tab, selected, config.output_root, args.on_existing, emit, available_courses=courses
        )
    print_summary(progress, time.monotonic() - started)


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments and preserve the CLI status codes for scripts and terminals."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "download" and not args.codes and not args.all and not is_interactive():
        parser.error("无参数下载需要交互终端，请使用 download <课程代码…> 或 download --all")
    if args.cmd == "web" and not 1 <= args.port <= 65535:
        parser.error("Web 端口必须在 1–65535 之间")
    try:
        config = resolve_config(getattr(args, "profile", None), warn)
        run(args, config)
    except InteractiveUnavailableError:
        print("[错误] 无法启动交互界面，请使用 download <课程代码…> 或 download --all", file=sys.stderr)
        return USAGE_EXIT_CODE
    except KeyboardInterrupt:
        log("\n[取消] 操作已中断")
        return CANCEL_EXIT_CODE
    except SyncError as error:
        print(f"[错误] {error}", file=sys.stderr)
        return 1
    return 0
