---
name: bb-crawler
description: 下载 CUHK BlackBoard（bb.cuhk.edu.cn）课程课件到本地。当用户要求"下载BB/BlackBoard课件"、"同步/更新课程附件"、"列出我的课程"、"登录BB"、"下载某门课（如 DEMO1001）的课件"、"关闭BB浏览器"、"切换BB浏览器profile"时使用。通过 scripts/bb_cli.py 的 login/list/download/stop/profile 子命令操作常驻 Edge 浏览器，浏览器常驻不反复杀进程。
---

# BlackBoard 课程课件下载（bb-crawler）

## 用途

从 CUHK BlackBoard 把课程课件递归下载到本 skill 的 `output/`，按课程代码选择或全部下载。浏览器为常驻模式：各子命令连接或按需启动浏览器，登录态持久化在浏览器 profile（默认本目录 `edge_profile`），无需反复登录。

## 前置条件

- 本机 Edge（路径自动探测，可用 `BB_EDGE_PATH` 或 `config.json` 覆盖）
- 项目 uv 环境含 DrissionPage 4.2+（`pyproject.toml`）
- 浏览器 profile 有 bb 登录态（无则先跑 `login` 手动完成 SSO）

## 运行

必须在项目 uv 环境运行（脚本依赖 DrissionPage），工作目录为本 skill 目录（即 `SKILL.md` 所在目录）：

```bash
cd <本 skill 目录>
uv run python scripts/bb_cli.py <子命令>
```

## 配置

本 skill 目录下的 `config.json`，不存在则全用默认值（可从 `config.example.json` 复制）：

| 键 | 默认 | 说明 |
|---|---|---|
| `browser_path` | 自动探测 | 浏览器可执行文件路径 |
| `port` | `9333` | 调试端口 |
| `profile` | skill 目录下 `edge_profile` | 浏览器数据目录（登录态） |
| `output_root` | skill 目录下 `output` | 课件下载根目录 |

优先级 **CLI 参数 > 环境变量 > `config.json` > 默认**，对应环境变量 `BB_EDGE_PATH` / `BB_PORT` / `BB_PROFILE` / `BB_OUTPUT_ROOT`。

## 子命令与浏览器生命周期

| 命令 | 作用 | 浏览器 |
|---|---|---|
| `login` | 启动/连接浏览器并确保登录（未登录触发 SSO 等人操作） | 保持 |
| `list` | 打印全部课程（代码 + 名称 + course_id） | 保持 |
| `download` | **交互多选课程**后下载到 `output/<课程名>/`（需终端） | 保持 |
| `download <代码…>` / `--all` | 脚本用法：按课程代码（大小写不敏感）或全部下载 | 保持 |
| `--on-existing merge\|skip\|overwrite` | 本地已有课程目录时怎么处理，默认 `merge`（只补缺失） | — |
| `stop` | 关闭常驻浏览器、释放端口 | 关闭 |
| `profile show/list/use/init` | 管理浏览器 profile（登录态目录） | — |
| `web` | 在 `http://127.0.0.1:8840/` 启动课程同步工作台 | 按任务连接 |

- 各命令连接端口 9333 的项目 Edge，或使用项目 profile 启动专用实例。
- 每个浏览器任务使用独立标签页，完成后释放连接。用 `stop` 可关闭项目 Edge。
- CLI 和 Web 通过同一浏览器锁串行运行，退出前释放本次任务的标签页和连接。

## agent 调用须知

无参数的 `download` 会弹交互选择器，**在非终端环境下会直接以退出码 2 报错退出**（不阻塞、
不挂起）。agent / 脚本一律用 `download <课程代码…>` 或 `download --all`，不要用无参数形式。

## 典型流程

人手动操作时：

1. 首次或登录态过期：`login`
2. 查看有哪些课：`list`
3. 下载：`download` 交互勾选（空格勾选 / `a` 全选 / `i` 反选 / 回车确认）
4. 用完关闭浏览器：`stop`

agent / 脚本调用时：

1. `list` 拿到课程代码，或直接 `download --all`
2. `download DEMO1001 DEMO1003` 按代码点名下载
3. `stop` 关闭浏览器

## profile（登录态目录）

默认 = 向上最近的含 `edge_profile` 的目录。

- `profile show` / `profile list` 查看当前与候选
- `profile use <路径>` 写入 `config.json` 设为默认
- `profile init [路径]` 初始化新 profile 并登录（端口被占用时先 `stop`）
- 各命令 `--profile <路径>` 临时覆盖一次

切换 profile 前若浏览器在跑，先 `stop` 避免端口冲突。

## 本地已有课程目录时的处理（`--on-existing`）

下载的课程在本地已存在时，脚本先记录该目录的名称与修改时间，再按 `--on-existing` 处理。
**不提问**，取值只有三种：

| 取值 | 效果 |
|---|---|
| `merge`（默认） | 保留本地目录，只补本地缺失的文件；已有文件不重新下载、不覆盖 |
| `skip` | 整门跳过，本地目录原样不动 |
| `overwrite` | 重新下载完整后替换旧目录，有附件未完成时保留原目录 |

`merge` 与 `skip` 都不删除任何本地数据，所以无人值守时用默认值即可；删除只会在显式传
`overwrite` 时发生。**课件更新以新增文件为主**，默认值就能拿到新文件。

**已知限制**：同名的文件被远程替换（文件名不变、内容变了）不会被发现。遇到这种情况就用
`download <该课程代码> --on-existing overwrite` 点名重下那一门。

按键无反应时，先把输入法切到英文态（中文态会截走按键）；也可以改用
`download <课程代码…>` 或 `download --all` 绕开所有交互。

## 文档地图

日常跑上面几条命令**不需要**读任何文档。只有下面这些情况才按需加载：

| 文档 | 什么时候读 |
|---|---|
| `references/page-structure.md` | 选择器失效、要改解析逻辑时 |
| `references/troubleshooting.md` | 遇到连接 / 下载 / 登录异常时 |
