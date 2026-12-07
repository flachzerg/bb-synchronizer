# bb-crawler 页面结构（实测选择器）

> 以下选择器均经实测验证（2026-08）。改脚本前先确认页面结构没变。

## 课程列表页

URL：`https://bb.cuhk.edu.cn/webapps/portal/execute/tabs/tabAction?tab_tab_group_id=_25_1`

- 表格 `#listContainer_datatable`，每行 `<tr id="listContainer_row:N">`
- 课程 ID：首列 `th a` 的 `onclick` 里 `window.open('/webapps/blackboard/execute/launcher?type=Course&id=_XXXXX_1&url=', ...)`，正则 `launcher\?type=Course&id=([^&']+)` 取 `_XXXXX_1`
- 课程名：第一个 `td .table-data-cell-value`
- 课程主页 URL = `BASE_URL/webapps/blackboard/execute/launcher?type=Course&id=<id>&url=`（访问后 302 到 modulepage）

## 课程主页 Content 定位

**不能取第一个 `a[href*='listContent.jsp']`**：`Assessment Scheme` 等菜单项也用 listContent.jsp，排在 Content 前面会定位到非根 Content，因此会遗漏课程内容页中的附件与子目录。

正确：`css:li[id^='paletteItem'] span[title='Content']` → 取该 span 的父级 `a` 的 href（`span.parent(1)`）。

## 内容页条目（`#content_listContainer`）

每个条目 `<li id="contentListItem:<id>" class="... liItem ...">`：

- 类型：`img.item_icon` 的 `alt`（`Content Folder` / `File` / `Item` / `Assignment` / `Web Link` / 其他）
- `Content Folder`：`h3 a` 的 href（listContent.jsp）→ 递归进入
- `Web Link`：记录链接，不下载
- 其他（File / Item / Assignment / 未知）：`.attachments li a` 中 href 含 `bbcswebdav` 的逐个下载（文本=文件名）；无附件且 `h3 a` 含 `bbcswebdav` 也下载。**Assignment 的附件在 `.attachments` 里，必须进这个分支**（曾漏下 HW01/HW02）
- 只处理顶层 `li.liItem`，`.attachments` 内的附件 `<li>` 不要当条目重复处理

## 文件下载

- `page.download.by_browser(url, save_path=...)` + `mission.wait(show=False, timeout=60)`（绕过 PDF 预览，继承浏览器登录态，保存名取服务器 Content-Disposition）
- bb 拒绝 requests 的 TLS 握手（`SSLV3_ALERT_HANDSHAKE_FAILURE`），不能用 requests/DownloadKit，必须走浏览器
