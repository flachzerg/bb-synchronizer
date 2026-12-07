# bb-crawler 已知问题与规避（实测）

## 1. 下载后的客户端收尾

旧命令曾在下载后卡在解释器收尾，原始原因仍不确定。当前入口通过 `browser_tab` 关闭任务标签页，并释放固定版本 DrissionPage 的本地 CDP 客户端。正常下载实测后 CLI 可直接退出，Web 进程可继续执行下一任务。

## 2. PageDisconnectedError 瞬断

- 现象：连接常驻浏览器后导航报 `PageDisconnectedError: 与页面的连接已断开`
- 原因：浏览器残留多个旧标签页，DrissionPage 挂到状态不稳的 tab
- 规避：每条命令用 `browser.new_tab()` 新开标签页操作、用完 `close()`，避免挂旧 tab
- **残留标签页的来源尚未定位**：实测在下载过程中把 Ctrl+C 送到命令后，标签数 4 → 5，多出的是浏览器的下载页（`edge://downloads-hub/`）。不能确定这是中断路径特有，还是正常完成也会遗留。判别方法：跑一次不触发下载的 `list` 看标签数是否 +0，再跑一次只含单个附件的 `download` 看是否 +1。`overwrite-decision` 里「中断不得遗留标签页」这条要求因此标注为**已知未满足**

## 3. PDF 预览不下载

- `co.disable_pdf_preview()`（4.2+）+ `download.by_browser()` 强制浏览器下载，绕过预览

## 4. 连接常驻浏览器的要求

- 端口 9333 需有 `page` 类型 tab（`edge://newtab`、`edge://settings` 等内部页不行），否则连接失败
- 同一 profile 同时只能运行一个 Edge 实例。连接失败时用 `stop` 关闭项目 Edge，程序会核对监听进程的 profile，再关闭该进程。

## 5. 登录态

- 登录一次 bb 后免登录（持久化在 profile）；未登录时点 `css:input[name='login']` 触发 ADFS SSO，等人完成（`login` 子命令）
- 非交互环境（agent / 管道 / 重定向）下不提问，直接按默认策略 `merge` 处理：保留本地目录、补齐缺失文件、不覆盖已有文件；删除只会在显式传 `--on-existing overwrite` 时发生
- 无参数的 `download` 在非交互环境直接以用法错误退出（退出码 2），需改用课程代码或 `--all`

## 6. profile 切换

- 切换 profile 前若浏览器在跑，先 `stop`（端口 9333 全局唯一，否则会连到旧 profile 的浏览器）
- `profile init` 会拒绝在端口被占用时初始化（提示先 stop）

## 7. 下载文件重名 `(1)`

- 现象：个别文件保存为 `xxx(1).pdf`
- 原因：下载的同名处理默认值为 `rename` —— 目标路径已有同名文件时自动改名加序号（`_units/downloader.py:27` 的默认值、`:191-193` 的改名分支）
- 现状：**已处理**。每次下载前统一设 `tab.set.when_download_file_exists('skip')`，同名文件不再下载、也不再改名，文件名与远程保持一致
- 跳过由 tab 级设置完成。`by_browser` 的单次 `file_exists` 参数会传输重复文件，并可能在下载未触发时抛出 `AttributeError`（`_units/clicker.py:171`）。实现见 `bb_synchronizer/blackboard.py` 中的 `download_file()`。
- 重跑同一个 Notebook 曾出现浏览器未返回下载任务的情况。若本地有同名候选文件，当前实现先用同源 HEAD 响应核对最终文件名和字节数。核对成功时直接记录已存在，其他文件仍由浏览器下载结果判定。

## 8. 4.2 定位语法：含空格的选择器必须加前缀

- 现象：`li.ele("h3 a")` 报 `LocatorError`
- 原因：DrissionPage 4.2 把含空格的定位字符串当 xpath 解析
- 规避：显式加前缀 —— `css:h3 a`、`css:.item_icon`、`css:.attachments li a`
