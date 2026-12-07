"""Regression tests for the shared synchronization flow."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bb_synchronizer.blackboard import Course
from bb_synchronizer.events import Event, Reporter
from bb_synchronizer.sync import download_courses


class DownloadCoursesTests(unittest.TestCase):
    """Exercise incremental destinations and the batch counters without Edge."""

    def test_uses_legacy_course_directory_for_incremental_sync(self) -> None:
        """Write missing files into the existing directory for the same course code."""
        course = Course("_42_1", "DEMO1001: New title", "https://example.invalid/")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            existing = root / "DEMO1001_Old title"
            existing.mkdir()
            marker = existing / "old.pdf"
            marker.write_bytes(b"original")
            events: list[Event] = []
            with patch("bb_synchronizer.sync.crawl_course") as crawl:
                download_courses(MagicMock(), [course], root, "merge", events.append)
            self.assertEqual(crawl.call_args.args[2], existing)
            self.assertEqual(marker.read_bytes(), b"original")
            self.assertTrue(any(event.kind == "course_existing" for event in events))

    def test_aggregates_file_outcomes_without_stopping_after_a_failure(self) -> None:
        """Retain every failed file and continue counting outcomes and courses."""
        course = Course("_42_1", "DEMO1001: Finance", "https://example.invalid/")
        skipped = Course("_43_1", "DEMO1002: Accounting", "https://example.invalid/")
        events: list[Event] = []

        def crawl(
            page: MagicMock, selected: Course, target: Path, report: Reporter
        ) -> None:
            """Emit every file outcome during the first course."""
            report(Event("file_failed", "week 1 / missing.pdf"))
            report(Event("file_downloaded", "week 1 / new.pdf"))
            report(Event("file_existing", "week 1 / old.pdf"))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "DEMO1002_ Accounting").mkdir()
            with patch("bb_synchronizer.sync.crawl_course", side_effect=crawl) as browser:
                result = download_courses(
                    MagicMock(), [course, skipped], root, "skip", events.append
                )
        self.assertEqual(browser.call_count, 1)
        self.assertEqual(
            (result.processed, result.skipped, result.downloaded, result.existing, result.failed),
            (2, 1, 1, 1, 1),
        )
        self.assertIn(Event("file_failed", "week 1 / missing.pdf"), events)

    def test_same_code_cannot_reuse_a_different_courses_directory(self) -> None:
        """Keep a different Blackboard course intact even when it has the same code."""
        first = Course("_42_1", "DEMO1001: Past term", "https://example.invalid/1")
        second = Course("_43_1", "DEMO1001: New term", "https://example.invalid/2")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            existing = root / "DEMO1001_ Past term"
            existing.mkdir()
            marker = existing / "past.pdf"
            marker.write_bytes(b"previous term")
            with patch("bb_synchronizer.sync.crawl_course") as crawl:
                download_courses(
                    MagicMock(), [second], root, "overwrite", MagicMock(),
                    available_courses=[first, second],
                )
            self.assertEqual(crawl.call_args.args[2], root / "DEMO1001_ New term")
            self.assertEqual(marker.read_bytes(), b"previous term")

    def test_incomplete_overwrite_keeps_existing_files(self) -> None:
        """Retain the original directory when the new download is incomplete."""
        course = Course("_42_1", "DEMO1001: Finance", "https://example.invalid/")
        events: list[Event] = []

        def crawl(
            page: MagicMock, selected: Course, target: Path, report: Reporter
        ) -> None:
            """Write one temporary download and report that another failed."""
            target.mkdir(parents=True, exist_ok=True)
            (target / "new.pdf").write_bytes(b"new attachment")
            report(Event("file_downloaded", "new.pdf"))
            report(Event("file_failed", "missing.pdf"))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            existing = root / "DEMO1001_ Finance"
            existing.mkdir()
            marker = existing / "old.pdf"
            marker.write_bytes(b"original")
            with patch("bb_synchronizer.sync.crawl_course", side_effect=crawl):
                result = download_courses(MagicMock(), [course], root, "overwrite", events.append)
            self.assertEqual(marker.read_bytes(), b"original")
            self.assertFalse((existing / "new.pdf").exists())
            self.assertEqual((result.downloaded, result.failed), (0, 1))

    def test_complete_overwrite_installs_the_replacement(self) -> None:
        """Publish successful downloads only after installing a complete replacement."""
        course = Course("_42_1", "DEMO1001: Finance", "https://example.invalid/")

        def crawl(
            page: MagicMock, selected: Course, target: Path, report: Reporter
        ) -> None:
            """Simulate finishing a new file in the staging directory."""
            (target / "new.pdf").write_bytes(b"new attachment")
            report(Event("file_downloaded", "new.pdf"))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            existing = root / "DEMO1001_ Finance"
            existing.mkdir()
            (existing / "old.pdf").write_bytes(b"original")
            with patch("bb_synchronizer.sync.crawl_course", side_effect=crawl):
                result = download_courses(MagicMock(), [course], root, "overwrite", MagicMock())
            self.assertEqual([path.name for path in root.iterdir()], [existing.name])
            self.assertFalse((existing / "old.pdf").exists())
            self.assertEqual((existing / "new.pdf").read_bytes(), b"new attachment")
            self.assertEqual((result.downloaded, result.failed), (1, 0))
