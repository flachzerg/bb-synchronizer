"""Manage the dedicated Edge instance and synchronize access across entry points."""

import errno
import os
import re
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from DrissionPage import Chromium, ChromiumOptions
from DrissionPage._functions.tools import port_is_using
from DrissionPage._pages.chromium_tab import ChromiumTab
from DrissionPage.errors import BrowserConnectError

from .config import ROOT, RuntimeConfig
from .events import Event, Reporter, SyncError

LOCALHOST = "127.0.0.1"
LOCK_FILE = ROOT / "tmp" / "browser.lock"
USER_DATA_ARG = re.compile(
    r'(?<!\S)(?:"--user-data-dir=([^"]+)"|--user-data-dir=(?:"([^"]+)"|(\S+)))',
    re.IGNORECASE,
)


class BrowserConnectionError(SyncError):
    """The dedicated browser's debugging connection could not be established."""


@contextmanager
def operation_lock(path: Path = LOCK_FILE) -> Iterator[None]:
    """Hold a nonblocking OS file lock while a browser operation is active."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise SyncError("已有 CLI 或 Web 任务正在使用浏览器，请等待它结束") from error
            raise
        yield


def require_profile_owner(config: RuntimeConfig) -> int | None:
    """Return the verified listener PID on Windows before attaching to it."""
    if os.name != "nt":
        return None
    result = subprocess.run(
        ["netstat.exe", "-ano", "-p", "tcp"],
        capture_output=True,
        text=True,
        encoding="ascii",
        errors="replace",
        check=True,
        timeout=8,
    )
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) != 5 or fields[0] != "TCP" or fields[2] != "0.0.0.0:0":
            continue
        if fields[1] not in (f"{LOCALHOST}:{config.port}", f"0.0.0.0:{config.port}"):
            continue
        pid = int(fields[-1])
        command = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()\n"
                f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}').CommandLine",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=8,
        ).stdout.strip()
        argument = USER_DATA_ARG.search(command)
        if argument:
            path = next(value for value in argument.groups() if value is not None)
            if Path(path).resolve() == config.profile.resolve():
                return pid
    raise SyncError(f"调试端口 {config.port} 已被其它进程或 profile 占用")


def connect_browser(config: RuntimeConfig, emit: Reporter) -> Chromium:
    """Attach to the matching Edge profile, or start it on the configured port."""
    running = port_is_using(LOCALHOST, config.port)
    if running:
        require_profile_owner(config)
    emit(Event("browser", "连接项目 Edge" if running else "启动项目 Edge"))
    options = ChromiumOptions()
    if config.browser_path:
        options.set_browser_path(config.browser_path)
    options.set_local_port(config.port)
    options.set_user_data_path(str(config.profile))
    options.disable_pdf_preview()
    if running:
        options.existing_only()
    try:
        return Chromium(options)
    except BrowserConnectError as error:
        raise BrowserConnectionError(
            f"无法连接项目 Edge（调试端口 {config.port}），请用 stop 关闭后重试"
        ) from error


@contextmanager
def browser_tab(
    config: RuntimeConfig, emit: Reporter, *, keep_tab: bool = False
) -> Iterator[ChromiumTab]:
    """Open a fresh task tab and release its connection while retaining Edge."""
    with operation_lock():
        browser = connect_browser(config, emit)
        try:
            tab = browser.new_tab()
            completed = False
            try:
                yield tab
                completed = True
            finally:
                if tab.states.is_alive:
                    if keep_tab and completed:
                        tab.disconnect()
                    else:
                        tab.close()
        finally:
            if browser.states.is_alive:
                # The pinned DrissionPage version exposes client-only teardown here.
                browser._stop()


def stop_browser(config: RuntimeConfig, emit: Reporter) -> bool:
    """Close the verified dedicated Edge instance and report whether it was running."""
    with operation_lock():
        if not port_is_using(LOCALHOST, config.port):
            return False
        try:
            browser = connect_browser(config, emit)
        except BrowserConnectionError:
            owner = require_profile_owner(config)
            if owner is None:
                raise
            emit(Event("browser", "调试连接不可用，关闭已核验的项目 Edge 进程"))
            subprocess.run(
                ["taskkill.exe", "/f", "/pid", str(owner)],
                capture_output=True, check=True, timeout=10,
            )
        else:
            browser.quit()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if not port_is_using(LOCALHOST, config.port):
                return True
            time.sleep(0.2)
        raise SyncError(f"已请求关闭 Edge，调试端口 {config.port} 仍被占用")
