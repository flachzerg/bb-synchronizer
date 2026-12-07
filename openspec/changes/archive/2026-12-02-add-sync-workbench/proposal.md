## Why

课程选择、Edge 会话、内容遍历、增量下载与终端输出都在同一个脚本里。新增 Web 入口需要复用同一套下载规则，并让两种入口都能看清当前课程、文件结果和汇总。

## What Changes

- 保留 `scripts/bb_cli.py` 的现有命令、参数、配置优先级、Edge 登录态及默认增量策略。
- 将配置、浏览器会话、Blackboard 解析、同步流程和呈现逻辑拆分。CLI 的课程列表与同步输出使用一致的列、状态和汇总。
- 增加本机 Web 工作台，支持加载课程、搜索、多选、设置已有目录处理策略和查看实时结果。
- 用 OpenCLI 操作浏览器走查 Web，使用真实 Blackboard 课程分别验证 CLI 和 Web 下载与重跑。

## Capabilities

### New Capabilities

- `sync-workbench`：本机课程选择、同步任务和结果查看。

### Modified Capabilities

- `file-download`：批量下载增加结果汇总，保留逐文件结果。
- `overwrite-decision`：按课程身份区分同代码目录，完整下载后替换已有目录。

## Impact

Python 3.11、现有 uv 锁定依赖和 Edge 配置继续生效。Web 资源在同一个 Python 进程内提供。本机操作沿用现有项目目录和配置文件。
