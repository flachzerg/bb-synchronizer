"""Read Blackboard courses, walk their content and download attachments in Edge."""

import re
import time
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit

from DrissionPage._pages.chromium_tab import ChromiumTab

from .events import Event, Reporter, SyncError

BASE_URL = "https://bb.cuhk.edu.cn"
COURSE_LIST_URL = f"{BASE_URL}/webapps/portal/execute/tabs/tabAction?tab_tab_group_id=_25_1"
LAUNCHER_RE = re.compile(r"launcher\?type=Course&id=([^&']+)")
INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAME = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$", re.IGNORECASE)
ATTACHMENT_HEADERS = """
async function(url) {
    let response;
    try {
        response = await fetch(url, {
            method: "HEAD",
            cache: "no-store",
            signal: AbortSignal.timeout(5000),
        });
    } catch (error) {
        if (error instanceof TypeError || error.name === "TimeoutError") return null;
        throw error;
    }
    if (response.status !== 200 || new URL(response.url).origin !== location.origin) return null;
    return [
        response.url,
        response.headers.get("Content-Disposition"),
        response.headers.get("Content-Length"),
    ];
}
"""


@dataclass(frozen=True, slots=True)
class Course:
    """A Blackboard course with the original listing title and launcher URL."""

    id: str
    name: str
    url: str

    @property
    def label(self) -> str:
        """Return a nonempty title for display and folder naming."""
        return self.name or self.id

    @property
    def code(self) -> str:
        """Return the code from the title prefix, falling back to the Blackboard ID."""
        prefix = re.split(r"[:：]", self.name, maxsplit=1)
        return prefix[0].strip() if len(prefix) > 1 and prefix[0].strip() else self.id

    @property
    def title(self) -> str:
        """Return the course name without a repeated code prefix."""
        parts = re.split(r"[:：]", self.name, maxsplit=1)
        return (parts[-1].strip() if len(parts) > 1 else self.name) or self.id


@dataclass(frozen=True, slots=True)
class ContentEntry:
    """A link collected before navigating away from the current content page."""

    kind: Literal["folder", "file", "link"]
    label: str
    href: str


def ensure_logged_in(tab: ChromiumTab, emit: Reporter, timeout: float = 240) -> None:
    """Reuse the authenticated portal session or wait for interactive Blackboard SSO."""
    tab.get(f"{BASE_URL}/")
    signed_in = "css:a[href*='action=logout']"
    if tab.ele(signed_in, timeout=2):
        emit(Event("login", "Blackboard 已登录"))
        return

    emit(Event("login_required", "请在项目 Edge 窗口完成 Blackboard 登录"))
    login = tab.ele("css:input[name='login']", timeout=5)
    if login:
        login.click()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if tab.ele(signed_in, timeout=min(2, max(0, deadline - time.monotonic()))):
            emit(Event("login", "Blackboard 登录成功"))
            return
    raise SyncError("Blackboard 登录超时，请在项目 Edge 中登录后重试")


def get_courses(tab: ChromiumTab) -> list[Course]:
    """Read the current user's Blackboard course list in its displayed order."""
    tab.get(COURSE_LIST_URL)
    tab.wait.doc_loaded()
    table = tab.ele("#listContainer_datatable", timeout=10)
    if not table:
        raise SyncError("Blackboard 课程页缺少课程列表 #listContainer_datatable")

    result: list[Course] = []
    for row in table.eles("css:tr[id^='listContainer_row:']", timeout=1):
        link = row.ele("css:th a", timeout=0)
        match = LAUNCHER_RE.search((link.attr("onclick") or "") if link else "")
        if match:
            course_id = match.group(1)
            cell = row.ele("css:td .table-data-cell-value", timeout=0)
            title = cell.text.strip() if cell else ""
            launcher = f"{BASE_URL}/webapps/blackboard/execute/launcher"
            result.append(Course(course_id, title, f"{launcher}?type=Course&id={course_id}&url="))
    return result


def safe_name(name: str, fallback: str = "folder") -> str:
    """Convert a remote title into one usable Windows path component."""
    cleaned = INVALID_NAME.sub("_", name).strip().rstrip(". ")
    if not cleaned:
        return fallback
    if RESERVED_NAME.fullmatch(cleaned.partition(".")[0]):
        return f"_{cleaned}"
    return cleaned


def has_verified_local_attachment(tab: ChromiumTab, name: str, url: str, target: Path) -> bool:
    """Check an existing local candidate against the authenticated response metadata."""
    filename = name.rsplit("/", 1)[-1]
    if not Path(filename).suffix or safe_name(filename, "") != filename:
        return False
    candidate = target / filename
    if not candidate.is_file():
        return False
    metadata = tab.run_js(ATTACHMENT_HEADERS, url, timeout=7)
    if not metadata:
        return False
    final_url, disposition, size = metadata
    if not size or not size.isascii() or not size.isdecimal():
        return False
    header = Message()
    if disposition:
        header["Content-Disposition"] = disposition
    remote_name = header.get_filename() or unquote(urlsplit(final_url).path.rsplit("/", 1)[-1])
    return remote_name == filename and 0 < int(size) == candidate.stat().st_size


def download_file(tab: ChromiumTab, name: str, url: str, target: Path) -> Event:
    """Download one attachment and distinguish new, existing and failed files."""
    target.mkdir(parents=True, exist_ok=True)
    if has_verified_local_attachment(tab, name, url, target):
        return Event("file_existing", name)
    # The per-tab setting skips duplicate transfers and avoids a 4.2.0b20
    # by_browser bug when a per-call file_exists value is passed without a mission.
    tab.set.when_download_file_exists("skip")
    mission = tab.download.by_browser(url, save_path=str(target))
    if not mission:
        return Event("file_failed", f"{name}（未触发下载任务）")
    try:
        final = mission.wait(show=False, timeout=60)
    except KeyboardInterrupt:
        mission.cancel()
        raise
    if final:
        return Event("file_downloaded", f"{name} → {Path(final).name}")
    if mission.state == "skipped":
        return Event("file_existing", name)
    return Event("file_failed", f"{name}（下载未完成，{mission.state}）")


def read_content(tab: ChromiumTab, url: str) -> list[ContentEntry] | None:
    """Snapshot folders, attachments and external links from one content page."""
    tab.get(url)
    container = tab.ele("#content_listContainer", timeout=10)
    if not container:
        return None
    tab.wait.eles_loaded("css:li.liItem", timeout=10, any_one=True)
    entries: list[ContentEntry] = []
    for item in container.eles("css:li.liItem", timeout=0):
        icon = item.ele("css:.item_icon", timeout=0)
        kind = icon.attr("alt") if icon else ""
        heading = item.ele("css:h3 a", timeout=0)
        title = heading.text.strip() if heading else ""
        href = (heading.attr("href") or "") if heading else ""
        if kind == "Content Folder":
            entries.append(ContentEntry("folder", title or "folder", href))
        elif kind == "Web Link":
            entries.append(ContentEntry("link", title, href))
        else:
            files: list[ContentEntry] = []
            for attachment in item.eles("css:.attachments li a", timeout=0):
                link = attachment.attr("href") or ""
                if "bbcswebdav" in link:
                    files.append(ContentEntry("file", attachment.text.strip(), link))
            if not files and "bbcswebdav" in href:
                files.append(ContentEntry("file", title, href))
            entries.extend(files)
    return entries


def scan_content(
    tab: ChromiumTab,
    url: str,
    course_dir: Path,
    relative: Path,
    emit: Reporter,
    ancestors: frozenset[str] = frozenset(),
) -> None:
    """Traverse folders depth-first and emit a result for every attachment."""
    folder_label = relative.as_posix() if relative.parts else "Content"
    if url in ancestors:
        emit(Event("course_issue", f"{folder_label} 出现循环目录链接"))
        return
    entries = read_content(tab, url)
    if entries is None:
        emit(Event("course_issue", f"{folder_label} 找不到内容列表"))
        return
    for entry in entries:
        label = (relative / entry.label).as_posix() if relative.parts else entry.label
        if entry.kind == "folder" and entry.href:
            child = relative / safe_name(entry.label)
            scan_content(tab, urljoin(url, entry.href), course_dir, child, emit, ancestors | {url})
        elif entry.kind == "folder":
            emit(Event("course_issue", f"{label} 缺少目录链接"))
        elif entry.kind == "file":
            target = course_dir / relative
            if not target.resolve().is_relative_to(course_dir.resolve()):
                raise SyncError(f"附件目标目录位于课程目录之外（{folder_label}）")
            attachment_url = urljoin(url, entry.href)
            emit(download_file(tab, label or "附件", attachment_url, target))
        elif entry.label:
            emit(Event("external_link", label))


def crawl_course(tab: ChromiumTab, course: Course, target: Path, emit: Reporter) -> None:
    """Open a course's main Content menu and synchronize its whole directory tree."""
    tab.set.load_mode.eager()
    tab.get(course.url)
    tab.wait.doc_loaded()
    content = tab.ele("css:li[id^='paletteItem'] span[title='Content']", timeout=10)
    parent = content.parent(1) if content else None
    href = parent.attr("href") if parent else None
    if not href:
        emit(Event("course_issue", f"{course.code} 找不到 Content 入口"))
        return
    scan_content(tab, urljoin(BASE_URL, href), target, Path(), emit)
