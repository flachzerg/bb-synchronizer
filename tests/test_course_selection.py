"""课程选择、已有目录策略与下载结果判定的行为测试（不需要浏览器、不需要 BB 登录态）。

源自 `tmp/questionary-course-selection/` 下的一次性探针，改成正式测试保留。
断言的对象是「对外可观察的行为」：选中集合、返回值映射、非终端回退、退出码、
三态下载日志。交互界面本身的按键渲染依赖真实终端，不在自动化范围内（见 README 的测试说明）。

运行：`uv run python -m unittest discover -s tests -v`
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from bb_synchronizer import cli as bb_cli
from bb_synchronizer.blackboard import Course, download_file
from bb_synchronizer.sync import DEFAULT_ON_EXISTING, ON_EXISTING_CHOICES, existing_course_action, match_courses

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "bb_cli.py"

COURSES = [
    Course("_1_1", "DEMO1001: Corporate Finance", "u1"),
    Course("_2_1", "DEMO1003: Investments", "u2"),
    Course("_3_1", "MAT2001: Linear Algebra", "u3"),
]


class FakeQuestion:
    """替身：记录构造参数，unsafe_ask 返回预设答案并计数。"""

    def __init__(self, result: list[str] | None) -> None:
        """Store a scripted selection."""
        self.result = result
        self.calls = 0
        self.kwargs: dict = {}

    def unsafe_ask(self) -> list[str] | None:
        """返回预设答案，并记录调用次数。"""
        self.calls += 1
        return self.result


def run_cli(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """以子进程运行 CLI，由调用方指定 stdin 形态。"""
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        **kwargs,
    )


class MatchCoursesTests(unittest.TestCase):
    """按课程代码点名匹配的语义（任务 2.4）。"""

    def test_lowercase_code_hits(self) -> None:
        """大小写不敏感。"""
        self.assertEqual([c.id for c in match_courses(COURSES, ["demo1003"], bb_cli.emit)], ["_2_1"])

    def test_name_substring_hits(self) -> None:
        """课程名称也参与子串匹配。"""
        self.assertEqual([c.id for c in match_courses(COURSES, ["finance"], bb_cli.emit)], ["_1_1"])

    def test_duplicate_codes_dedupe_keep_order(self) -> None:
        """多个代码命中的同一门课去重，并保持首次出现的顺序。"""
        got = match_courses(COURSES, ["DEMO1003", "DEMO1001", "DEMO1003"], bb_cli.emit)
        self.assertEqual([c.id for c in got], ["_2_1", "_1_1"])

    def test_no_match_returns_empty(self) -> None:
        """无匹配时返回空，不抛异常（调用方负责警告）。"""
        self.assertEqual(match_courses(COURSES, ["NOPE"], bb_cli.emit), [])

    def test_unmatched_code_does_not_block_others(self) -> None:
        """某个代码无匹配不影响其余代码。"""
        got = match_courses(COURSES, ["NOPE", "MAT2001"], bb_cli.emit)
        self.assertEqual([c.id for c in got], ["_3_1"])


class SelectCoursesTests(unittest.TestCase):
    """交互多选的返回值与参数透传（任务 2.1）。"""

    def setUp(self) -> None:
        """用替身替换 questionary.checkbox。"""
        self.real = bb_cli.questionary.checkbox

    def tearDown(self) -> None:
        """还原。"""
        bb_cli.questionary.checkbox = self.real

    def _patch(self, result: list[str] | None) -> FakeQuestion:
        """让 checkbox 返回指定答案的替身。"""
        fake = FakeQuestion(result)
        bb_cli.questionary.checkbox = lambda *a, **k: (fake.kwargs.update(k), fake)[1]
        return fake

    def test_maps_selection_back_to_courses(self) -> None:
        """返回值是课程 dict，且保持选择顺序。"""
        self._patch(["_3_1", "_1_1"])
        picked = bb_cli.select_courses(COURSES)
        self.assertEqual([c.id for c in picked], ["_3_1", "_1_1"])

    def test_choice_title_has_code_and_name(self) -> None:
        """列表项显示「课程代码 + 课程名称」。"""
        fake = self._patch(["_1_1"])
        bb_cli.select_courses(COURSES)
        self.assertEqual(fake.kwargs["choices"][0].title, "_1_1  DEMO1001: Corporate Finance")

    def test_chinese_hint_passed(self) -> None:
        """中文键位提示覆盖 questionary 的默认英文 instruction。"""
        fake = self._patch(["_1_1"])
        bb_cli.select_courses(COURSES)
        self.assertEqual(fake.kwargs["instruction"], bb_cli.SELECT_HINT)

    def test_zero_selection_rejected(self) -> None:
        """零选择被 validate 拦下并给出提示。"""
        fake = self._patch(["_1_1"])
        bb_cli.select_courses(COURSES)
        self.assertEqual(fake.kwargs["validate"]([]), "至少选择一门课程（空格勾选，a 全选）")

    def test_non_empty_selection_accepted(self) -> None:
        """有选择则通过校验。"""
        fake = self._patch(["_1_1"])
        bb_cli.select_courses(COURSES)
        self.assertIs(fake.kwargs["validate"](["_1_1"]), True)

    def test_unavailable_console_raises(self) -> None:
        """选择器起不来时抛 InteractiveUnavailableError，交由调用方提示。"""
        real_ask = bb_cli.ask
        bb_cli.ask = lambda q: None
        try:
            with self.assertRaises(bb_cli.InteractiveUnavailableError):
                bb_cli.select_courses(COURSES)
        finally:
            bb_cli.ask = real_ask


class QuestionaryOrderingTests(unittest.TestCase):
    """依赖 questionary 的返回顺序契约：逆序勾选仍按列表顺序返回。"""

    def test_returns_in_choice_order(self) -> None:
        """升版本后若此断言失败，需重新确认 spec 中「按列表顺序下载」的表述。"""
        from questionary.prompts.common import Choice, InquirerControl

        ic = InquirerControl([Choice(title=f"c{i}", value=f"c{i}") for i in range(3)])
        ic.selected_options = ["c2", "c0"]
        self.assertEqual([c.value for c in ic.get_selected_values()], ["c0", "c2"])


class ExistingCourseActionTests(unittest.TestCase):
    """已有目录的处理策略映射（`overwrite-decision` 的四条场景）。"""

    def setUp(self) -> None:
        """准备一个真实存在的目录用于「已存在」分支。"""
        self._tmp = tempfile.TemporaryDirectory()
        self.existing = Path(self._tmp.name)

    def tearDown(self) -> None:
        """清理临时目录。"""
        self._tmp.cleanup()

    def test_no_existing_dir_ignores_strategy(self) -> None:
        """没有同名目录时策略不产生影响，一律按可直接下载处理。"""
        for strategy in ON_EXISTING_CHOICES:
            with self.subTest(strategy=strategy):
                self.assertEqual(existing_course_action(strategy, None), "merge")

    def test_default_strategy_is_merge(self) -> None:
        """默认策略为增量，且对已存在的目录不做删除。"""
        self.assertEqual(DEFAULT_ON_EXISTING, "merge")
        self.assertEqual(existing_course_action(DEFAULT_ON_EXISTING, self.existing), "merge")

    def test_skip_keeps_local_dir(self) -> None:
        """选择跳过时策略原样返回，目录仍在。"""
        self.assertEqual(existing_course_action("skip", self.existing), "skip")
        self.assertTrue(self.existing.is_dir())

    def test_overwrite_selected_but_does_not_delete_here(self) -> None:
        """策略函数只回答「该做什么」，绝不自己删东西。"""
        self.assertEqual(existing_course_action("overwrite", self.existing), "overwrite")
        self.assertTrue(self.existing.is_dir(), "删除必须发生在调用方，不在策略里")

    def test_strategy_choices_match_spec(self) -> None:
        """三选一的取值与 spec 一致。"""
        self.assertEqual(ON_EXISTING_CHOICES, ("merge", "skip", "overwrite"))


class FakeMission:
    """替身：模拟 DownloadMission 的 wait() 与 state。

    wait() 的返回契约照抄真库：final_path 有值则返回它，否则返回 False
    （因此「已存在」与「未下载」在返回值上无法区分）。
    """

    def __init__(self, state: str, final: str | None = None) -> None:
        """Store the simulated browser result."""
        self.state = state
        self.final_path = final
        self.waited = 0

    def wait(
        self, show: bool = True, timeout: float | None = None, cancel_if_timeout: bool = True
    ) -> str | bool:
        """返回落盘路径，没有则返回 False。"""
        self.waited += 1
        return self.final_path if self.final_path else False


class FakeDownload:
    """替身：记录 by_browser 的调用参数，返回预设结果。"""

    def __init__(self, result: FakeMission | bool) -> None:
        """Store the mission or its false sentinel."""
        self._result = result
        self.calls: list[tuple[str, dict]] = []

    def by_browser(self, url: str, **kwargs: Any) -> FakeMission | bool:
        """记录参数并返回预设结果。"""
        self.calls.append((url, kwargs))
        return self._result


class FakeSetter:
    """替身：记录 tab 级 when_download_file_exists 的取值。"""

    def __init__(self) -> None:
        """Start with no recorded duplicate handling settings."""
        self.modes: list[str] = []

    def when_download_file_exists(self, mode: str) -> None:
        """记录设置过的取值。"""
        self.modes.append(mode)


class FakeTab:
    """只实现 download_file 用到的那几处接口。"""

    def __init__(self, result: FakeMission | bool, headers: list[str | None] | None = None) -> None:
        """Expose the downloader and settings used by the browser adapter."""
        self.download = FakeDownload(result)
        self.set = FakeSetter()
        self.headers = headers

    def run_js(self, script: str, url: str, *, timeout: float) -> list[str | None] | None:
        """Return the response metadata from an authenticated HEAD request."""
        return self.headers


class DownloadFileResultTests(unittest.TestCase):
    """三种下载结果的判定与日志（`file-download` 的「如实记录」要求）。

    关键回归点：`by_browser` 在下载未触发时返回假值，此时**不得**对它调用 wait()，
    也不得把结果记成「已下载」。旧实现无条件调 wait()，会抛 AttributeError 中断整次命令。
    """

    def setUp(self) -> None:
        """Collect rendered events and create an isolated target directory."""
        self.lines: list[str] = []
        self._tmp = tempfile.TemporaryDirectory()
        self.local = Path(self._tmp.name) / "course"

    def tearDown(self) -> None:
        """Clean up the isolated test directory."""
        self._tmp.cleanup()

    def _run(self, result: FakeMission | bool) -> FakeTab:
        """跑一次 download_file，返回替身 tab 以便断言调用参数。"""
        tab = FakeTab(result)
        event = download_file(tab, "讲义.pdf", "http://x/讲义.pdf", self.local)
        self.lines.append(bb_cli.format_event(event) or "")
        return tab

    def test_downloaded_records_final_name(self) -> None:
        """下载成功：日志给出落盘文件名。"""
        self._run(FakeMission("completed", str(self.local / "讲义.pdf")))
        self.assertTrue(any("[下载完成]" in ln and "讲义.pdf" in ln for ln in self.lines))

    def test_existing_recorded_as_existing_not_downloaded(self) -> None:
        """task 状态为 skipped：记为「已存在」，不得与失败混为一谈。"""
        mission = FakeMission("skipped")
        self._run(mission)
        self.assertTrue(any("[已存在]" in ln for ln in self.lines))
        self.assertFalse(any("[未下载]" in ln for ln in self.lines))
        self.assertEqual(mission.waited, 1)

    def test_not_triggered_does_not_raise_and_is_not_recorded_as_downloaded(self) -> None:
        """by_browser 返回假值：不抛异常、不记为已下载、且根本没调用 wait()。"""
        tab = self._run(False)
        self.assertTrue(any("[未下载]" in ln for ln in self.lines))
        self.assertFalse(any("[下载完成]" in ln for ln in self.lines))

    def test_not_triggered_is_not_confused_with_existing(self) -> None:
        """没触发与本地已存在必须区分开，否则增量模式下日志会失真。"""
        self._run(False)
        self.assertFalse(any("[已存在]" in ln for ln in self.lines))

    def test_skip_set_at_tab_level_only(self) -> None:
        """跳过靠 tab 级设置完成；不得传 by_browser 的 file_exists。

        传了它既省不下传输（正文会完整传完再丢弃），又会在下载未触发时让库内部
        抛 AttributeError，堵死失败路径。实测见 tmp/incremental-sync/probe_skip_return.py。
        """
        tab = self._run(FakeMission("completed", str(self.local / "a.pdf")))
        self.assertEqual(tab.set.modes, ["skip"])
        self.assertNotIn("file_exists", tab.download.calls[0][1])

    def test_target_dir_is_created(self) -> None:
        """目标目录不存在时被创建。"""
        self._run(FakeMission("completed", str(self.local / "a.pdf")))
        self.assertTrue(self.local.is_dir())

    def test_authoritative_saved_filename_avoids_a_second_browser_download(self) -> None:
        """Use Blackboard's final URL and matching size to identify a local attachment."""
        self.local.mkdir()
        (self.local / "讲义.pdf").write_bytes(b"pdf")
        tab = FakeTab(False, ["https://example.invalid/%E8%AE%B2%E4%B9%89.pdf", None, "3"])
        event = download_file(tab, "week 1/讲义.pdf", "https://example.invalid/resource", self.local)
        self.assertEqual(event.kind, "file_existing")
        self.assertEqual(tab.download.calls, [])

    def test_different_remote_filename_is_not_skipped_based_on_label(self) -> None:
        """A matching title alone is insufficient to mark a different attachment as existing."""
        self.local.mkdir()
        (self.local / "讲义.pdf").write_bytes(b"pdf")
        tab = FakeTab(
            FakeMission("completed", str(self.local / "other.pdf")),
            ["https://example.invalid/other.pdf", None, "3"],
        )
        event = download_file(tab, "讲义.pdf", "https://example.invalid/resource", self.local)
        self.assertEqual(event.kind, "file_downloaded")
        self.assertEqual(len(tab.download.calls), 1)


class NonInteractiveFallbackTests(unittest.TestCase):
    """非终端环境下的端到端回退（任务 2.2）。"""

    def test_piped_download_without_args_exits_2(self) -> None:
        """管道中无参数 download 立即以用法错误退出，不等待输入、不拉起浏览器。"""
        proc = run_cli(["download"], input="")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("download --all", proc.stderr)
        self.assertNotIn("[浏览器]", proc.stdout)

    def test_help_works(self) -> None:
        """模块可导入、argparse 正常。"""
        self.assertEqual(run_cli(["download", "--help"]).returncode, 0)

    @unittest.skipUnless(sys.platform == "win32", "nul 设备的 isatty 误报仅 Windows")
    def test_devnull_stdin_is_reported_interactive(self) -> None:
        """已知误报：Windows 上 stdin 指向 nul 设备时 isatty() 返回真。

        这条断言是**故意记录现状**：它正是 is_interactive() 只能当快路径、
        不能当判据的原因。若将来换掉这个判断依据，此测试应当一起改。
        """
        proc = subprocess.run(
            [sys.executable, "-c", "import sys; print(sys.stdin.isatty())"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(proc.stdout.strip(), "True")


if __name__ == "__main__":
    unittest.main()
