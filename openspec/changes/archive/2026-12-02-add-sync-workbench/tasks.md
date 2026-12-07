## 1. 共享同步逻辑和 CLI

- [x] 1.1 补充旧目录增量定位与混合文件状态的回归用例，确认原 CLI 的 26 项测试基线。
- [x] 1.2 抽取配置、浏览器、Blackboard 解析及同步模块，将原脚本改为兼容入口。
- [x] 1.3 调整课程清单、批次进度和下载汇总，检查现有交互及退出码。运行 `uv run --locked --no-sync python -m unittest discover -s tests -v`。

## 2. 本机工作台

- [x] 2.1 实现任务输入验证、运行中互斥、共享进度和本机 HTTP 路由，通过回归用例覆盖无效选择和任务冲突。
- [x] 2.2 实现课程搜索、批量选择、同步策略与进度结果页面。通过 `node --check bb_synchronizer/static/app.js` 和 OpenCLI 浏览器走查。

## 3. 真实下载验收

- [x] 3.1 通过 CLI 加载真实课程、下载和重复增量同步，验证目录、文件大小、哈希和时间戳。
- [x] 3.2 通过 OpenCLI 在独立输出目录中点击选课、下载和增量重跑，核对页面统计和磁盘结果。
- [x] 3.3 更新说明，运行 Python 回归、前端语法检查和 `openspec validate --all --strict --no-interactive`。
