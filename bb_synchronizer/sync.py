"""Select courses, apply the storage strategy and aggregate outcomes."""

import shutil
import tempfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from DrissionPage._pages.chromium_tab import ChromiumTab

from .blackboard import Course, crawl_course, safe_name
from .config import ROOT
from .events import Event, Reporter, SyncError

ON_EXISTING_CHOICES = ("merge", "skip", "overwrite")
DEFAULT_ON_EXISTING = "merge"


@dataclass(slots=True)
class Progress:
    """Course and attachment totals accumulated from a synchronization batch."""

    total: int
    processed: int = 0
    skipped: int = 0
    downloaded: int = 0
    existing: int = 0
    failed: int = 0
    issues: int = 0
    current: str | None = None

    def record(self, event: Event) -> None:
        """Apply one shared course or file event to the live totals."""
        match event.kind:
            case "course_started":
                self.current = event.message
            case "course_skipped":
                self.processed += 1
                self.skipped += 1
                self.current = None
            case "course_finished":
                self.processed += 1
                self.current = None
            case "file_downloaded":
                self.downloaded += 1
            case "file_existing":
                self.existing += 1
            case "file_failed":
                self.failed += 1
            case "course_issue":
                self.issues += 1


def match_courses(
    courses: Sequence[Course], codes: Sequence[str], emit: Reporter
) -> list[Course]:
    """Match ID and title substrings case-insensitively and deduplicate in request order."""
    selected: dict[str, Course] = {}
    for value in codes:
        query = value.strip().casefold()
        hits = [
            course for course in courses
            if query and (query in course.id.casefold() or query in course.name.casefold())
        ]
        if not hits:
            emit(Event("warning", f"未找到匹配课程 {value}"))
        selected.update((course.id, course) for course in hits)
    return list(selected.values())


def find_existing_course_dir(
    canonical: Path, course: Course, *, allow_legacy: bool
) -> Path | None:
    """Prefer the current title and then a unique legacy directory for this code."""
    if canonical.is_dir():
        return canonical
    if not allow_legacy or not canonical.parent.is_dir():
        return None
    code = course.code.casefold()
    matches = [
        directory for directory in canonical.parent.iterdir()
        if directory.is_dir()
        and (directory.name.casefold() == code or directory.name.casefold().startswith(code + "_"))
    ]
    return matches[0] if len(matches) == 1 else None


def existing_course_action(strategy: str, existing: Path | None) -> str:
    """Use the requested strategy only when there is a local course directory."""
    return strategy if existing is not None else DEFAULT_ON_EXISTING


def overwrite_course(
    tab: ChromiumTab, course: Course, existing: Path, emit: Reporter
) -> None:
    """Download a full replacement before swapping out an existing course directory."""
    root = existing.parent.resolve()
    stage = Path(tempfile.mkdtemp(prefix=".bb-sync-", dir=root)).resolve()
    if stage.parent != root:
        raise SyncError("课程覆盖的临时目录位于输出目录之外")
    incoming = stage / "incoming"
    backup = stage / "original"
    results: list[Event] = []
    replaced = False

    def collect(event: Event) -> None:
        """Defer successful file counts until the new files are installed."""
        results.append(event)
        if event.kind != "file_downloaded":
            emit(event)

    try:
        incoming.mkdir()
        emit(Event("course_overwrite", "重新下载完成后替换已有目录"))
        crawl_course(tab, course, incoming, collect)
        if any(event.kind in ("file_failed", "course_issue") for event in results):
            emit(Event("warning", f"覆盖未完成，已保留 {existing.name}"))
            return
        try:
            existing.rename(backup)
            incoming.rename(existing)
        except (OSError, KeyboardInterrupt):
            if backup.exists() and not existing.exists():
                backup.rename(existing)
            raise
        replaced = True
        emit(Event("course_overwrite", f"已替换 {existing.name}"))
        for event in results:
            if event.kind == "file_downloaded":
                emit(event)
    finally:
        if replaced or not backup.exists():
            shutil.rmtree(stage)


def download_courses(
    tab: ChromiumTab,
    courses: Sequence[Course],
    root: Path,
    strategy: str,
    emit: Reporter,
    *,
    available_courses: Sequence[Course] | None = None,
) -> Progress:
    """Synchronize the selected courses in order and return the batch totals."""
    progress = Progress(len(courses))
    browser_downloads = ROOT / "tmp" / "browser-downloads"
    browser_downloads.mkdir(parents=True, exist_ok=True)
    tab.browser.set.download_path(str(browser_downloads))
    catalog = available_courses if available_courses is not None else courses
    codes = Counter(course.code.casefold() for course in catalog)
    names = Counter(safe_name(course.label, course.id).casefold() for course in catalog)

    def publish(event: Event) -> None:
        """Update the batch totals and forward the event to its caller."""
        progress.record(event)
        emit(event)

    for index, course in enumerate(courses, start=1):
        publish(Event("course_started", f"[{index}/{len(courses)}] {course.label}"))
        name = safe_name(course.label, course.id)
        if names[name.casefold()] > 1:
            name = f"{name}_{safe_name(course.id)}"
        target = root / name
        existing = find_existing_course_dir(
            target, course, allow_legacy=codes[course.code.casefold()] == 1
        )
        action = existing_course_action(strategy, existing)
        if existing is not None:
            modified = datetime.fromtimestamp(existing.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            publish(Event("course_existing", f"{existing.name} · 修改于 {modified}"))
            if action == "skip":
                publish(Event("course_skipped", f"{course.code} 已有目录"))
                continue
            if existing.resolve().parent != root.resolve() or existing.is_symlink():
                raise SyncError(f"课程目录指向其它位置（{existing.name}）")
            if action == "overwrite":
                overwrite_course(tab, course, existing, publish)
                publish(Event("course_finished", course.code))
                continue
            target = existing
        crawl_course(tab, course, target, publish)
        publish(Event("course_finished", course.code))
    return progress
