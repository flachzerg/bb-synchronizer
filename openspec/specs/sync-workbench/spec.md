# sync-workbench Specification

## Purpose

在本机浏览器选择 Blackboard 课程和下载策略。工作台显示连接状态、当前课程、逐文件结果和分项合计，重新打开页面时还可以查看最新任务。

## Requirements

### Requirement: 本机课程工作台

工具 SHALL 提供仅监听本机的 Web 入口，并使用当前项目的 Blackboard 会话和下载目录。

#### Scenario: 使用已有登录态加载课程

- **WHEN** 用户打开工作台并加载课程
- **THEN** 工作台显示与 CLI 相同的课程代码、名称与 Blackboard ID

#### Scenario: 需要登录

- **WHEN** Blackboard 会话需要重新登录
- **THEN** 工作台提示用户在专用 Edge 窗口完成登录，并在登录完成后展示课程

### Requirement: 选择课程并查看同步结果

工作台 SHALL 支持搜索、多选和同步。同步 SHALL 使用和 CLI 一致的已有目录策略与附件状态。

#### Scenario: 下载指定课程

- **WHEN** 用户选择课程并开始同步
- **THEN** 工具只同步被选中的课程，页面显示当前进度、附件结果与最终汇总

#### Scenario: 增量重跑

- **WHEN** 用户重复同步同一门课并使用默认策略
- **THEN** 本地已有文件保持原样，结果将它们标记为已存在

#### Scenario: 覆盖已有目录

- **WHEN** 用户选择覆盖
- **THEN** 页面要求确认下载范围，确认后才可开始同步

#### Scenario: 有任务运行中

- **WHEN** 已有同步或课程刷新任务且收到另一个任务请求
- **THEN** 工具继续当前任务并告知请求方已有任务在运行
