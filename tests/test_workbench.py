"""Regression tests for the workbench job lifecycle and course selection."""

import unittest
from contextlib import nullcontext
from http import HTTPStatus
from pathlib import Path
from threading import Event as ThreadEvent
from unittest.mock import MagicMock, patch

from bb_synchronizer.blackboard import Course
from bb_synchronizer.config import RuntimeConfig
from bb_synchronizer.events import Event, Reporter
from bb_synchronizer.sync import Progress
from bb_synchronizer.web import RequestError, Workbench

COURSES = [
    Course("_1_1", "DEMO1001: Finance", "https://example.invalid/1"),
    Course("_2_1", "DEMO1002: Accounting", "https://example.invalid/2"),
]


class WorkbenchTests(unittest.TestCase):
    """Exercise job inputs and progress without a real browser session."""

    def setUp(self) -> None:
        """Use a browser stub and load a small course list through the normal job path."""
        self.app = Workbench(RuntimeConfig(None, 9333, Path("profile"), Path("output")))
        self.addCleanup(self.app.join)
        self.tab = MagicMock()
        browser = patch("bb_synchronizer.web.browser_tab", return_value=nullcontext(self.tab))
        login = patch("bb_synchronizer.web.ensure_logged_in")
        catalog = patch("bb_synchronizer.web.get_courses", return_value=COURSES)
        self.addCleanup(browser.stop)
        self.addCleanup(login.stop)
        self.addCleanup(catalog.stop)
        browser.start()
        login.start()
        self.catalog = catalog.start()
        self.app.start({"action": "courses"})
        self.app.join()

    def test_validates_course_ids_and_explicit_overwrite_confirmation(self) -> None:
        """Reject missing IDs, unknown IDs and unconfirmed overwrite requests."""
        for request in (
            {"action": "download", "course_ids": []},
            {"action": "download", "course_ids": ["DEMO1002"]},
            {"action": "download", "course_ids": ["_2_1"], "strategy": "overwrite"},
        ):
            with self.subTest(request=request), self.assertRaises(RequestError) as caught:
                self.app.start(request)
            self.assertEqual(caught.exception.status, HTTPStatus.BAD_REQUEST)

    def test_conflict_preserves_running_job(self) -> None:
        """Reject a second request until the current browser operation releases its slot."""
        release = ThreadEvent()

        def load(tab: MagicMock) -> list[Course]:
            """Pause a running refresh until the conflict has been checked."""
            release.wait(timeout=5)
            return COURSES

        with patch("bb_synchronizer.web.get_courses", side_effect=load):
            try:
                job_id = self.app.start({"action": "courses"})
                with self.assertRaises(RequestError) as caught:
                    self.app.start({"action": "courses"})
                self.assertEqual(caught.exception.status, HTTPStatus.CONFLICT)
                self.assertEqual(self.app.snapshot()["job"]["id"], job_id)
            finally:
                release.set()
                self.app.join()

    def test_downloading_one_course_exposes_a_live_and_final_file_count(self) -> None:
        """Forward the exact course and make the result accessible after completion."""

        def download(
            tab: MagicMock, courses: list[Course], root: Path, strategy: str, emit: Reporter,
            *, available_courses: list[Course] | None = None,
        ) -> Progress:
            """Simulate a browser download into the selected output root."""
            emit(Event("file_downloaded", "Lecture → lecture.pdf"))
            emit(Event("course_finished", courses[0].code))
            return Progress(1, processed=1, downloaded=1)

        with patch("bb_synchronizer.web.download_courses", side_effect=download) as sync:
            job_id = self.app.start({"action": "download", "course_ids": ["_2_1"]})
            self.app.join()
        self.assertEqual(sync.call_args.args[1:4], ([COURSES[1]], Path("output"), "merge"))
        job = self.app.snapshot()["job"]
        self.assertEqual(job["id"], job_id)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["progress"]["downloaded"], 1)
        self.assertEqual(job["progress"]["processed"], 1)
        self.assertEqual(job["events"][0]["kind"], "file_downloaded")

    def test_stale_course_selection_cannot_overwrite_after_reauthentication(self) -> None:
        """Recheck the authorized course list before the download can touch files."""
        self.catalog.return_value = [COURSES[0]]
        with patch("bb_synchronizer.web.download_courses") as sync:
            with self.assertLogs("bb_synchronizer.web", level="ERROR"):
                self.app.start({
                    "action": "download", "course_ids": ["_2_1"],
                    "strategy": "overwrite", "confirmed": True,
                })
                self.app.join()
        sync.assert_not_called()
        state = self.app.snapshot()
        self.assertEqual(state["job"]["status"], "failed")
        self.assertEqual([course["id"] for course in state["courses"]], ["_1_1"])
