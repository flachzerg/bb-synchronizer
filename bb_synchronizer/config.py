"""Resolve runtime settings and preserve the existing local configuration format."""

import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .events import SyncError

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
DEFAULT_PORT = 9333


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """Browser and output settings for one CLI invocation or Web server."""

    browser_path: str | None
    port: int
    profile: Path
    output_root: Path


def default_profile() -> Path:
    """Find the existing profile according to the legacy upward search."""
    scripts = ROOT / "scripts"
    for directory in (scripts, *scripts.parents):
        candidate = directory / "edge_profile"
        if candidate.is_dir():
            return candidate
    return ROOT / "edge_profile"


def read_config() -> dict[str, Any]:
    """Read the optional config file and surface malformed configuration."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise SyncError(f"读取 config.json 失败（{type(error).__name__}）") from error
    if not isinstance(data, dict):
        raise SyncError("config.json 必须包含一个 JSON 对象")
    return data


def save_profile(path: Path) -> None:
    """Write the chosen profile while retaining all other configuration keys."""
    data = {**read_config(), "profile": str(path)}
    CONFIG_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def registry_edge_path() -> str | None:
    """Return the installed Edge path from Windows App Paths, if present."""
    if os.name != "nt":
        return None
    import winreg

    subkey = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    locations = (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, winreg.KEY_READ),
    )
    for hive, flags in locations:
        try:
            with winreg.OpenKey(hive, subkey, 0, flags) as key:
                path, _ = winreg.QueryValueEx(key, None)
        except FileNotFoundError:
            continue
        if path and Path(path).is_file():
            return str(path)
    return None


def resolve_browser_path(
    values: dict[str, Any], warn: Callable[[str], None]
) -> str | None:
    """Find Edge using the configured paths followed by local detection."""
    for source, raw in (
        ("BB_EDGE_PATH", os.environ.get("BB_EDGE_PATH")),
        ("config.json browser_path", values.get("browser_path")),
    ):
        if raw:
            path = Path(str(raw)).expanduser()
            if path.is_file():
                return str(path.resolve())
            warn(f"{source} 指向的浏览器文件不存在")
    if found := shutil.which("msedge.exe") or registry_edge_path():
        return found
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            candidate = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def resolve_config(
    profile_override: str | None, warn: Callable[[str], None]
) -> RuntimeConfig:
    """Resolve CLI overrides, environment variables, config and defaults in order."""
    values = read_config()
    port_value = os.environ.get("BB_PORT") or values.get("port") or DEFAULT_PORT
    try:
        port = int(port_value)
        valid_port = 1 <= port <= 65535
    except (TypeError, ValueError):
        valid_port = False
    if not valid_port:
        warn(f"调试端口无效，使用默认端口 {DEFAULT_PORT}")
        port = DEFAULT_PORT

    profile = default_profile()
    profile_value = profile_override or os.environ.get("BB_PROFILE") or values.get("profile")
    if profile_value:
        candidate = Path(str(profile_value)).expanduser().resolve()
        if candidate.is_dir():
            profile = candidate
        else:
            warn(f"profile 目录不存在，使用默认目录 {profile}")

    output = os.environ.get("BB_OUTPUT_ROOT") or values.get("output_root")
    output_root = Path(str(output)).expanduser().resolve() if output else ROOT / "output"
    return RuntimeConfig(resolve_browser_path(values, warn), port, profile, output_root)
