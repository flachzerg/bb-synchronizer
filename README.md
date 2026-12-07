# BB Synchronizer

在 Web 工作台或终端选择课程，将 CUHK Blackboard 的课件与作业附件按原目录结构同步到本机。两个入口共用 Edge 登录态、已有目录策略和下载结果。

## Web 工作台

在项目目录运行以下命令，然后打开 [课程同步工作台](http://127.0.0.1:8840/)。

```powershell
uv run python scripts/bb_cli.py web
```

工作台自动读取课程。需要登录时，跟随页面提示在专用 Edge 中完成 SSO。搜索课程名称、代码或 Blackboard ID，勾选课程后点击同步。页面显示处理进度、每份附件的结果和合计。页面重新打开时可以继续查看服务进程中的最新任务。

用 `web --port 8841` 可指定 Web 端口。工作台监听 `127.0.0.1`，页面资源随 Python 服务提供。

## 目录结构

```
bb_synchronizer/
├── SKILL.md                    # skill 定义（供 Claude 操作）
├── README.md                   # 本文件：人类使用说明
├── scripts/
│   └── bb_cli.py               # 兼容 CLI 与 Web 启动入口
├── bb_synchronizer/
│   ├── cli.py                  # 参数、终端选课与输出
│   ├── config.py               # 运行配置
│   ├── browser.py              # Edge 会话与入口互斥
│   ├── blackboard.py           # 站点解析与浏览器下载
│   ├── events.py、sync.py      # 同步事件、目录策略和计数
│   ├── web.py                  # 本机 HTTP 与任务状态
│   └── static/                 # HTML、CSS 和浏览器交互
├── references/                 # 选择器与已知坑（改解析逻辑时看）
│   ├── page-structure.md
│   └── troubleshooting.md
├── tests/                      # CLI、共享同步和 Web 任务回归测试
├── config.example.json         # 配置模板，复制为 config.json 后按需修改
├── pyproject.toml              # uv 依赖（drissionpage==4.2.0b20）
├── uv.lock
│
├── config.json                 # 本机配置（gitignore）
├── edge_profile/               # 浏览器 profile，含 bb 登录态（gitignore）
├── output/                     # 下载的课件，按课程名分目录（gitignore）
└── archive/                    # 旧代码与试错流水（gitignore）
```

## 前置条件

- Windows + Edge
- [uv](https://docs.astral.sh/uv/) 管理 Python 环境
- 安装依赖：`cd <本 skill 目录> && uv sync`
- 首次运行时在项目 Edge 完成 Blackboard SSO

## 快速开始

```powershell
uv run python scripts/bb_cli.py list                              # 看有哪些课
uv run python scripts/bb_cli.py download                          # 交互勾选要下载的课
uv run python scripts/bb_cli.py download DEMO1001 DEMO1003          # 脚本用法：按代码点名
uv run python scripts/bb_cli.py download --all                    # 脚本用法：全部下载
uv run python scripts/bb_cli.py stop                              # 关闭常驻浏览器
```

`download` 不带参数时在终端里列出全部课程供勾选：**空格**勾选、**↑↓** 移动、
**a** 全选/取消全选、**i** 反选、**回车**确认，至少选一门才能提交，**Ctrl+C** 取消。
按键没反应时先把输入法切到英文态（中文态会截走按键）。

`download` 不带参数**需要终端**：agent / 管道 / 重定向等非终端环境下会直接报错退出
（退出码 2），请改用 `download <课程代码…>` 或 `download --all`。

各命令复用项目 Edge 或按需启动，任务结束后关闭本次操作标签页。用 `stop` 关闭项目 Edge。Web 和 CLI 的浏览器任务依次执行。

## 配置

复制 `config.example.json` 为 `config.json` 后按需修改（`config.json` 已 gitignore，不进版本控制）：

| 键 | 默认 | 说明 |
|---|---|---|
| `browser_path` | 自动探测 | 浏览器可执行文件路径。留空则依次尝试 `PATH` → 注册表 → `Program Files (x86)` / `Program Files` / `%LOCALAPPDATA%` 下的 Edge |
| `port` | `9333` | 调试端口 |
| `profile` | `edge_profile` | 浏览器数据目录（登录态所在） |
| `output_root` | `output` | 课件下载根目录 |

优先级 **CLI 参数 > 环境变量 > `config.json` > 默认**，环境变量依次为 `BB_EDGE_PATH` / `BB_PORT` / `BB_PROFILE` / `BB_OUTPUT_ROOT`。例如临时换端口：

```powershell
$env:BB_PORT = "9444"
uv run python scripts/bb_cli.py list
```

## 子命令

| 命令 | 说明 |
|---|---|
| `login [--profile P]` | 启动/连接浏览器并确保登录 |
| `list [--profile P]` | 按列打印课程代码、Blackboard ID 和名称 |
| `download [--profile P]` | 交互多选课程后下载（需终端） |
| `download <代码…\|--all> [--profile P] [--on-existing M]` | 脚本用法：按课程代码（大小写不敏感）或全部下载 |
| `stop [--profile P]` | 关闭常驻浏览器 |
| `profile show/list/use/init` | 管理浏览器 profile（登录态目录） |
| `web [--port 8840] [--profile P]` | 启动本机 Web 工作台 |

`--on-existing` 取 `merge`（默认）/ `skip` / `overwrite`，决定本地已有课程目录时怎么处理，
见下文「已有课程目录时怎么处理」。

## 下载结构

每门课写入 `output/<课程名>/`，冒号等非法字符替换为下划线。同步保留 Content 下的子目录，以及 Assignment、Item 和 File 中的附件。

## 已有课程目录时怎么处理

默认**增量**：本地已存在的课程目录不动，只把本地缺失的文件补下来，已有的文件既不重新
下载也不覆盖。所以第二次跑 `download --all` 不会白干，也不会动你已有的目录。

要改行为用 `--on-existing`：

```bash
uv run python scripts/bb_cli.py download --all                       # 默认 merge：只补缺失
uv run python scripts/bb_cli.py download --all --on-existing skip    # 本地已有的一律跳过
uv run python scripts/bb_cli.py download DEMO2001 --on-existing overwrite   # 下载完整后替换这门课的旧目录
```

| 取值 | 效果 | 会删本地数据吗 |
|---|---|---|
| `merge`（默认） | 补齐缺失文件，已有文件不动 | 不会 |
| `skip` | 本地已有的课程整门跳过 | 不会 |
| `overwrite` | 重新下载完整后替换旧目录 | 会替换该课程的旧文件 |

覆盖需显式选择 `overwrite`。Web 会显示确认对话框，重新下载遇到缺失附件或内容异常时，保留原课程目录。旧目录优先按完整课程名匹配。同代码对应多个 Blackboard ID 时按完整名称区分，同名课程追加 ID。

**已知限制**：同名的文件被远程替换（文件名不变、内容变了）不会被发现 —— 检测这个需要
另外记住远程的状态，目前没做。遇到就用 `--on-existing overwrite` 点名重下那门课。

CLI 同步时按 **Ctrl+C** 停止后续处理，已完成的文件保留在本地。

## 测试

```powershell
uv run --locked --no-sync python -m unittest discover -s tests -v
node --check bb_synchronizer/static/app.js
openspec validate --all --strict --no-interactive
```

回归测试覆盖课程选择、下载结果、已有目录策略和 Web 任务状态。实际浏览器验收用独立输出目录，通过 CLI 和 OpenCLI 驱动的 Web 工作台操作真实课程。验收范围见 OpenSpec 的 `add-sync-workbench` 变更记录。

## profile 管理

默认 profile = 本目录 `edge_profile`。

- `profile show` / `profile list` 查看
- `profile use <路径>` 写入 `config.json` 设为默认
- `--profile <路径>` 单次覆盖
- `profile init [路径]` 初始化新 profile（端口被占用时先 `stop`）
