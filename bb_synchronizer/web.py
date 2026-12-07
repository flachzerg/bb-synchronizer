"""Local HTTP interface for selecting courses and following a sync job."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from subprocess import SubprocessError
from threading import Lock, Thread
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from DrissionPage.errors import BaseError as BrowserError

from .blackboard import Course, ensure_logged_in, get_courses
from .browser import LOCALHOST, browser_tab
from .config import RuntimeConfig
from .events import Event, SyncError
from .sync import DEFAULT_ON_EXISTING, ON_EXISTING_CHOICES, Progress, download_courses

LOG = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
MAX_REQUEST_BYTES = 64 * 1024


class RequestError(ValueError):
    """An invalid job request with a corresponding HTTP status."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        """Store the status and an actionable message for the client."""
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class Job:
    """A course refresh or download with a replayable progress log."""

    id: int
    action: Literal["courses", "download"]
    progress: Progress
    events: list[Event] = field(default_factory=list)
    status: str = "running"
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    error: str | None = None

    def snapshot(self, offset: int) -> dict[str, Any]:
        """Serialize live totals and events starting at the requested offset."""
        return {
            "id": self.id,
            "action": self.action,
            "status": self.status,
            "error": self.error,
            "elapsed": round((self.finished or time.monotonic()) - self.started, 1),
            "progress": asdict(self.progress),
            "events": [asdict(event) for event in self.events[offset:]],
            "event_count": len(self.events),
        }


class Workbench:
    """Own the active job and the most recently loaded Blackboard courses."""

    def __init__(self, config: RuntimeConfig) -> None:
        """Create a workbench without opening Edge until the first request."""
        self.config = config
        self._lock = Lock()
        self._courses: list[Course] | None = None
        self._job: Job | None = None
        self._worker: Thread | None = None
        self._next_id = 1

    def start(self, request: dict[str, Any]) -> int:
        """Validate and start a job if the workbench is currently idle."""
        action = request.get("action")
        if action not in ("courses", "download"):
            raise RequestError(HTTPStatus.BAD_REQUEST, "任务类型无效")
        with self._lock:
            if self._job and self._job.status == "running":
                raise RequestError(HTTPStatus.CONFLICT, "已有任务在运行")
            courses: list[Course] = []
            strategy = DEFAULT_ON_EXISTING
            if action == "download":
                courses, strategy = self._selection(request)
            job = Job(self._next_id, action, Progress(len(courses)))
            self._next_id += 1
            self._job = job
            self._worker = Thread(
                target=self._execute, args=(job, courses, strategy), name=f"bb-sync-{job.id}"
            )
            self._worker.start()
            return job.id

    def _selection(self, request: dict[str, Any]) -> tuple[list[Course], str]:
        """Resolve course IDs and the strategy from a request under the state lock."""
        ids = request.get("course_ids")
        if not isinstance(ids, list) or not ids or any(not isinstance(cid, str) for cid in ids):
            raise RequestError(HTTPStatus.BAD_REQUEST, "请选择至少一门课程")
        courses = [course for course in self._courses or [] if course.id in ids]
        if len(courses) != len(set(ids)):
            raise RequestError(HTTPStatus.BAD_REQUEST, "课程列表已变化，请刷新后重新选择")
        strategy = request.get("strategy", DEFAULT_ON_EXISTING)
        if strategy not in ON_EXISTING_CHOICES:
            raise RequestError(HTTPStatus.BAD_REQUEST, "下载策略无效")
        if strategy == "overwrite" and request.get("confirmed") is not True:
            raise RequestError(HTTPStatus.BAD_REQUEST, "请确认后再覆盖已有课程")
        return courses, strategy

    def _execute(self, job: Job, courses: list[Course], strategy: str) -> None:
        """Run one browser operation and publish its result even if it fails."""
        loaded = None
        succeeded = False
        error_message = "任务异常结束，详情见工作台启动终端"

        def publish(event: Event) -> None:
            """Publish an event and update the counters under the state lock."""
            with self._lock:
                job.events.append(event)
                job.progress.record(event)

        try:
            with browser_tab(self.config, publish) as tab:
                ensure_logged_in(tab, publish)
                loaded = get_courses(tab)
                if job.action == "download":
                    ids = {course.id for course in courses}
                    selected = [course for course in loaded if course.id in ids]
                    if len(selected) != len(ids):
                        raise SyncError("当前 Blackboard 账号的课程列表已变化，请重新选择")
                    download_courses(
                        tab, selected, self.config.output_root, strategy, publish,
                        available_courses=loaded,
                    )
            succeeded = True
        except (SyncError, BrowserError, OSError, SubprocessError) as error:
            LOG.exception("Blackboard %s 任务 %d 失败", job.action, job.id)
            if isinstance(error, SyncError):
                error_message = str(error)
        finally:
            with self._lock:
                if loaded is not None:
                    self._courses = loaded
                job.status = "completed" if succeeded else "failed"
                job.error = None if succeeded else error_message
                job.finished = time.monotonic()

    def snapshot(self, job_id: int = 0, after: int = 0) -> dict[str, Any]:
        """Return course metadata and replay progress for the current job."""
        with self._lock:
            job = self._job
            offset = min(max(after, 0), len(job.events)) if job and job.id == job_id else 0
            return {
                "output_root": str(self.config.output_root),
                "courses_loaded": self._courses is not None,
                "courses": [
                    {"id": course.id, "code": course.code, "name": course.title}
                    for course in self._courses or []
                ],
                "job": job.snapshot(offset) if job else None,
            }

    def join(self) -> None:
        """Wait for the current worker to finish before shutting down the process."""
        with self._lock:
            worker = self._worker
        if worker:
            worker.join()


class WorkbenchServer(ThreadingHTTPServer):
    """Serve static assets and job operations on an IPv4 loopback address."""

    def __init__(self, config: RuntimeConfig, port: int) -> None:
        """Bind to loopback and create the shared job state."""
        self.workbench = Workbench(config)
        super().__init__((LOCALHOST, port), WorkbenchHandler)
        self.host = f"{LOCALHOST}:{self.server_port}"
        self.origin = f"http://{self.host}"


class WorkbenchHandler(BaseHTTPRequestHandler):
    """Dispatch the local workbench routes and enforce same-origin writes."""

    server: WorkbenchServer

    def setup(self) -> None:
        """Bound the request read time for each accepted socket."""
        self.request.settimeout(10)
        super().setup()

    def log_message(self, format: str, *args: Any) -> None:
        """Keep routine UI polling out of the normal CLI output."""
        LOG.debug(format, *args)

    def respond(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        """Send a complete response with local app cache and embedding rules."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def json_response(self, status: HTTPStatus, body: dict[str, Any]) -> None:
        """Encode and write a JSON API response."""
        self.respond(
            status, json.dumps(body, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_GET(self) -> None:
        """Return the application assets or the current job snapshot."""
        if self.headers.get("Host") != self.server.host:
            self.json_response(HTTPStatus.FORBIDDEN, {"error": "请使用工作台的本机地址"})
            return
        request = urlsplit(self.path)
        if request.path == "/api/state":
            query = parse_qs(request.query)
            try:
                job_id = int(query.get("job", ["0"])[0])
                after = int(query.get("after", ["0"])[0])
            except ValueError:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": "任务游标无效"})
                return
            self.json_response(HTTPStatus.OK, self.server.workbench.snapshot(job_id, after))
        elif request.path in ASSETS:
            filename, content_type = ASSETS[request.path]
            self.respond(HTTPStatus.OK, (STATIC_DIR / filename).read_bytes(), content_type)
        elif request.path == "/favicon.ico":
            self.respond(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
        else:
            self.json_response(HTTPStatus.NOT_FOUND, {"error": "页面不存在"})

    def read_request(self) -> dict[str, Any]:
        """Decode a size-bounded JSON object from the request body."""
        if self.headers.get_content_type() != "application/json":
            raise RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "请求格式必须是 JSON")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise RequestError(HTTPStatus.BAD_REQUEST, "请求长度无效") from error
        if size > MAX_REQUEST_BYTES:
            raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求内容过大")
        if size <= 0:
            raise RequestError(HTTPStatus.BAD_REQUEST, "请求内容为空")
        try:
            payload = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError) as error:
            raise RequestError(HTTPStatus.BAD_REQUEST, "无法解析请求内容") from error
        if not isinstance(payload, dict):
            raise RequestError(HTTPStatus.BAD_REQUEST, "请求必须是 JSON 对象")
        return payload

    def do_POST(self) -> None:
        """Accept a same-origin refresh or download request."""
        if self.path != "/api/jobs":
            self.json_response(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})
            return
        if self.headers.get("Host") != self.server.host or self.headers.get("Origin") != self.server.origin:
            self.json_response(HTTPStatus.FORBIDDEN, {"error": "请从本机工作台提交任务"})
            return
        try:
            job_id = self.server.workbench.start(self.read_request())
        except RequestError as error:
            self.json_response(error.status, {"error": str(error)})
        else:
            self.json_response(HTTPStatus.ACCEPTED, {"job_id": job_id})


def serve(config: RuntimeConfig, port: int) -> None:
    """Run the loopback workbench until the user interrupts the CLI."""
    try:
        server = WorkbenchServer(config, port)
    except OSError as error:
        raise SyncError(f"无法监听 Web 端口 {port}（{error.strerror}）") from error
    with server:
        print(f"\nBlackboard 同步工作台  {server.origin}", flush=True)
        print(f"  下载目录  {config.output_root}", flush=True)
        print("  按 Ctrl+C 关闭工作台", flush=True)
        try:
            server.serve_forever()
        finally:
            server.workbench.join()
