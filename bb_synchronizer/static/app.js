/** @typedef {{ id: string, code: string, name: string }} Course */
/** @typedef {{ kind: string, message: string }} SyncEvent */
/** @typedef {{ total: number, processed: number, skipped: number, downloaded: number, existing: number, failed: number, issues: number, current: string | null }} Progress */
/** @typedef {{ id: number, action: "courses" | "download", status: "running" | "completed" | "failed", error: string | null, elapsed: number, progress: Progress, events: SyncEvent[], event_count: number }} Job */
/** @typedef {{ courses: Course[], courses_loaded: boolean, job: Job | null, output_root: string }} Snapshot */
/** @typedef {{ action: "courses" | "download", course_ids?: string[], strategy?: string, confirmed?: boolean }} JobRequest */

const connection = document.getElementById("connection");
const connectionLabel = document.getElementById("connection-label");
const notice = document.getElementById("notice");
const refreshButton = document.getElementById("refresh-courses");
const search = document.getElementById("course-search");
const table = document.getElementById("courses-table");
const rows = document.getElementById("course-rows");
const courseEmpty = document.getElementById("course-empty");
const selectVisible = document.getElementById("select-visible");
const selectionCount = document.getElementById("selection-count");
const courseTotal = document.getElementById("course-total");
const outputRoot = document.getElementById("output-root");
const form = document.getElementById("sync-form");
const strategy = document.getElementById("strategy");
const strategyDescription = document.getElementById("strategy-description");
const downloadButton = document.getElementById("start-download");
const downloadLabel = document.getElementById("download-label");
const status = document.getElementById("job-status");
const progressBar = document.getElementById("course-progress");
const progressCount = document.getElementById("progress-count");
const currentCourse = document.getElementById("current-course");
const filesDownloaded = document.getElementById("files-downloaded");
const filesExisting = document.getElementById("files-existing");
const filesFailed = document.getElementById("files-failed");
const jobDetail = document.getElementById("job-detail");
const activity = document.getElementById("activity");
const activityCount = document.getElementById("activity-count");
const activityEmpty = document.getElementById("activity-empty");
const eventList = document.getElementById("event-list");
const overwriteDialog = document.getElementById("overwrite-dialog");
const overwriteText = document.getElementById("overwrite-text");

const descriptions = {
  merge: "仅下载本地缺失的文件。",
  skip: "已有本地目录的课程将整门跳过。",
  overwrite: "重新下载完整后替换选中课程的已有目录。",
};

const eventLabels = {
  browser: "浏览器",
  login: "登录",
  login_required: "等待登录",
  warning: "警告",
  course_started: "课程",
  course_existing: "本地目录",
  course_skipped: "跳过课程",
  course_overwrite: "覆盖",
  course_issue: "内容异常",
  file_downloaded: "已下载",
  file_existing: "已存在",
  file_failed: "未下载",
  external_link: "外链",
};

/** @type {Snapshot} */
let snapshot = { courses: [], courses_loaded: false, job: null, output_root: "" };
/** @type {Set<string>} */
const selected = new Set();
/** @type {Course[]} */
let displayed = [];
/** @type {JobRequest | null} */
let confirmation = null;
let busySubmitting = false;
let jobId = 0;
let eventOffset = 0;
let loginMessage = "";
let requestError = "";
let connectionError = "";
let pollTimer = 0;
let requestSequence = 0;

/**
 * Update a text node only when needed, including screen-reader live regions.
 * @param {HTMLElement} element
 * @param {string | number} value
 * @returns {void}
 */
function text(element, value) {
  const next = String(value);
  if (element.textContent !== next) {
    element.textContent = next;
  }
}

/**
 * Fetch and decode a local API response.
 * @param {string} path
 * @param {RequestInit} [options]
 * @returns {Promise<any>}
 */
async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "工作台请求失败");
  }
  return data;
}

/**
 * Create one searchable, keyboard-selectable course row.
 * @param {Course} course
 * @returns {HTMLTableRowElement}
 */
function courseRow(course) {
  const row = document.createElement("tr");
  const checkCell = row.insertCell();
  checkCell.className = "check-cell";
  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.dataset.courseId = course.id;
  checkbox.setAttribute("aria-label", "选择 " + course.code + " " + course.name);
  checkCell.append(checkbox);

  const code = row.insertCell();
  code.className = "code-cell";
  code.textContent = course.code;
  const info = row.insertCell();
  const name = document.createElement("span");
  name.className = "course-name";
  name.textContent = course.name;
  const id = document.createElement("span");
  id.className = "course-id";
  id.textContent = course.id;
  info.append(name, id);
  return row;
}

/** Redraw rows after the course list or search filter changes. @returns {void} */
function drawCourses() {
  const query = search.value.trim().toLocaleLowerCase();
  displayed = snapshot.courses.filter((course) =>
    [course.code, course.name, course.id].some((field) => field.toLocaleLowerCase().includes(query)),
  );
  rows.replaceChildren(...displayed.map(courseRow));
  table.hidden = displayed.length === 0;
  courseEmpty.hidden = displayed.length > 0;
  updateControls();
}

/** Reflect selection, loading and strategy in the available controls. @returns {void} */
function updateControls() {
  const running = snapshot.job?.status === "running";
  const busy = running || busySubmitting;
  const selection = selected.size;
  const visibleSelected = displayed.filter((course) => selected.has(course.id)).length;
  refreshButton.disabled = busy;
  selectVisible.disabled = busy || displayed.length === 0;
  selectVisible.checked = displayed.length > 0 && visibleSelected === displayed.length;
  selectVisible.indeterminate = visibleSelected > 0 && visibleSelected < displayed.length;
  strategy.disabled = busy;
  downloadButton.disabled = busy || selection === 0;
  text(selectionCount, "已选 " + selection + " 门");
  text(downloadLabel, selection ? "同步 " + selection + " 门课程" : "开始同步");
  text(strategyDescription, descriptions[strategy.value]);
  strategyDescription.dataset.state = strategy.value === "overwrite" ? "error" : "idle";
  const total = snapshot.courses.length;
  text(courseTotal, snapshot.courses_loaded ? total + " 门" : "—");
  for (const checkbox of rows.querySelectorAll("input[data-course-id]")) {
    checkbox.checked = selected.has(checkbox.dataset.courseId);
    checkbox.disabled = busy;
    checkbox.closest("tr").classList.toggle("selected", checkbox.checked);
  }
  if (total && !displayed.length) {
    text(courseEmpty, "没有匹配的课程");
  } else if (snapshot.courses_loaded) {
    text(courseEmpty, "当前账号没有可下载的课程");
  } else if (busy) {
    text(courseEmpty, loginMessage ? "等待 Blackboard 登录…" : "正在读取课程…");
  } else {
    text(courseEmpty, "点击「刷新课程」加载 Blackboard 课程");
  }
}

/**
 * Append fresh events without moving a reader who has scrolled up.
 * @param {SyncEvent[]} events
 * @returns {void}
 */
function appendEvents(events) {
  const follow = eventList.scrollHeight - eventList.scrollTop - eventList.clientHeight < 28;
  for (const event of events) {
    if (event.kind === "login_required") loginMessage = event.message;
    if (event.kind === "login") loginMessage = "";
    const label = eventLabels[event.kind];
    if (!label) continue;
    const line = document.createElement("li");
    line.dataset.kind = event.kind;
    const tag = document.createElement("span");
    tag.className = "event-label";
    tag.textContent = label;
    const message = document.createElement("span");
    message.className = "event-message";
    message.textContent = event.message;
    line.append(tag, message);
    eventList.append(line);
  }
  if (follow) eventList.scrollTop = eventList.scrollHeight;
  text(activityCount, eventList.childElementCount);
  activityEmpty.hidden = eventList.childElementCount > 0;
}

/**
 * Display one batch's counters, current course and final status.
 * @param {Job | null} job
 * @returns {void}
 */
function drawProgress(job) {
  const counters = job?.progress;
  const running = job?.status === "running";
  const partial = (counters?.failed || 0) + (counters?.issues || 0) > 0;
  let label = "待开始";
  let state = "idle";
  if (running) {
    label = job.action === "courses" ? "读取课程" : "同步中";
    state = "running";
  } else if (job?.status === "failed") {
    label = "任务失败";
    state = "failed";
  } else if (job?.action === "download") {
    label = partial ? "完成 · 有异常" : "已完成";
    state = partial ? "warning" : "completed";
  }
  status.dataset.state = state;
  text(status, label);
  progressBar.max = counters?.total || 1;
  progressBar.value = counters?.processed || 0;
  text(progressCount, (counters?.processed || 0) + " / " + (counters?.total || 0));
  text(filesDownloaded, counters?.downloaded || 0);
  text(filesExisting, counters?.existing || 0);
  text(filesFailed, counters?.failed || 0);
  filesFailed.dataset.positive = String((counters?.failed || 0) > 0);
  currentCourse.hidden = !running || !counters?.current;
  text(currentCourse, counters?.current || "");

  const details = [];
  if (counters?.skipped) details.push("跳过 " + counters.skipped + " 门");
  if (counters?.issues) details.push("内容异常 " + counters.issues + " 项");
  if (job?.action === "download" && !running) details.push("用时 " + job.elapsed.toFixed(1) + " 秒");
  jobDetail.hidden = details.length === 0;
  text(jobDetail, details.join(" · "));
}

/** Display connection and operational errors without erasing the last results. @returns {void} */
function drawNotice() {
  const running = snapshot.job?.status === "running";
  const error = requestError || connectionError || snapshot.job?.error || "";
  const waiting = running ? loginMessage : "";
  const message = error || waiting;
  notice.hidden = !message;
  notice.dataset.state = error ? "error" : "waiting";
  text(notice, message);
  if (connectionError || snapshot.job?.status === "failed") {
    connection.dataset.state = "error";
    text(connectionLabel, "连接异常");
  } else if (waiting) {
    connection.dataset.state = "waiting";
    text(connectionLabel, "等待登录");
  } else if (snapshot.courses_loaded) {
    connection.dataset.state = "ready";
    text(connectionLabel, "Blackboard 已连接");
  } else {
    connection.dataset.state = "idle";
    text(connectionLabel, running ? "连接中" : "等待连接");
  }
}

/**
 * Update the UI with a course list, job snapshot and new events.
 * @param {Snapshot} next
 * @returns {void}
 */
function showSnapshot(next) {
  const coursesChanged = JSON.stringify(next.courses) !== JSON.stringify(snapshot.courses);
  snapshot = next;
  const job = next.job;
  if ((job?.id || 0) !== jobId) {
    jobId = job?.id || 0;
    eventOffset = 0;
    loginMessage = "";
    eventList.replaceChildren();
    activity.open = job?.action === "download";
  }
  appendEvents(job?.events || []);
  eventOffset = job?.event_count || 0;
  text(outputRoot, next.output_root);
  drawProgress(job);
  drawNotice();

  if (coursesChanged || displayed.length === 0) {
    const available = new Set(next.courses.map((course) => course.id));
    for (const id of selected) {
      if (!available.has(id)) selected.delete(id);
    }
    drawCourses();
  } else {
    updateControls();
  }
}

/** Fetch the newest state and schedule the next poll. @returns {Promise<void>} */
async function refresh() {
  window.clearTimeout(pollTimer);
  const sequence = ++requestSequence;
  const query = new URLSearchParams({ job: String(jobId), after: String(eventOffset) });
  try {
    const result = await api("/api/state?" + query);
    if (sequence !== requestSequence) return;
    connectionError = "";
    showSnapshot(result);
  } catch (error) {
    if (sequence !== requestSequence) return;
    connectionError = "无法读取工作台状态。请检查启动终端。";
    drawNotice();
  } finally {
    if (sequence === requestSequence) {
      const active = snapshot.job?.status === "running";
      pollTimer = window.setTimeout(refresh, active ? 750 : 3000);
    }
  }
}

/**
 * Start a job and read its server-assigned state.
 * @param {JobRequest} request
 * @returns {Promise<void>}
 */
async function submit(request) {
  if (busySubmitting || snapshot.job?.status === "running") return;
  busySubmitting = true;
  requestError = "";
  updateControls();
  drawNotice();
  try {
    await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
  } catch (error) {
    requestError = error.message;
  } finally {
    busySubmitting = false;
    await refresh();
    updateControls();
  }
}

refreshButton.addEventListener("click", () => submit({ action: "courses" }));
search.addEventListener("input", drawCourses);
strategy.addEventListener("change", updateControls);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") refresh();
});

rows.addEventListener("change", (event) => {
  const checkbox = event.target;
  if (!(checkbox instanceof HTMLInputElement) || !checkbox.dataset.courseId) return;
  if (checkbox.checked) selected.add(checkbox.dataset.courseId);
  else selected.delete(checkbox.dataset.courseId);
  updateControls();
});

selectVisible.addEventListener("change", () => {
  for (const course of displayed) {
    if (selectVisible.checked) selected.add(course.id);
    else selected.delete(course.id);
  }
  updateControls();
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (downloadButton.disabled) return;
  /** @type {JobRequest} */
  const request = { action: "download", course_ids: Array.from(selected), strategy: strategy.value };
  if (strategy.value === "overwrite") {
    confirmation = { ...request, confirmed: true };
    overwriteDialog.returnValue = "";
    text(overwriteText, "选中的 " + selected.size + " 门课程将重新下载。下载完整后会替换各门课程的旧目录与文件。");
    overwriteDialog.showModal();
  } else {
    submit(request);
  }
});

overwriteDialog.addEventListener("close", () => {
  if (overwriteDialog.returnValue === "overwrite" && confirmation) submit(confirmation);
  confirmation = null;
});

await refresh();
if (!snapshot.courses_loaded && !snapshot.job && !connectionError) {
  await submit({ action: "courses" });
}
