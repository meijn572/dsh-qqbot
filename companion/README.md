# Companion Phase 1

Companion 使用 DSH 官方桌面入口。TypeScript Adapter 负责原生会话、事件和工具，独立 Python Core 通过 UTF-8 JSON-lines 持有 SQLite。已验证版本为 DSH Desktop 0.2.1-rc.3、Node 22 和 Python 3.14。

## 在隔离环境验证

从 `companion` 目录运行：

```powershell
python -B tests/core_test.py -v
$env:COMPANION_TEST_DSH = 'D:/ds_harness'
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node tests/verify-native.mjs
```

原生脚本使用隔离的 Web Host 和安装包内的 Desktop Host。确定性模型通过真实 session RPC 走完原话搜索、片段读取、索引建立、带证据的画像修订和新会话初始化。脚本还验证原生来源坐标、取消、重启后回放补收、未知身份、合成 followup、附件引用及独立任务结果。Desktop Host 验证不包含 Electron 窗口或真实模型。

在临时 Windows 用户或 VM 中可准备项目的 Desktop profile：

```powershell
node scripts/prepare-desktop.mjs --data-dir .state --python 'D:/python/python.exe' --fixture
$env:DSH_HOME = (Resolve-Path '.state/dsh').Path
$env:DSH_AGENTS_HOME = (Resolve-Path '.state/agents').Path
Start-Process 'D:/ds_harness/DeepSeek Harness.exe'
```

夹具依次输入 `TEST_FIRST I collect amber kites.`、`TEST_BUILD Organize what I collect.`、`TEST_OLD Continue this session.`，再创建新会话，输入 `TEST_NEXT amber kites`。用 `TEST_CANCEL` 检查停止。退出后用 `python -B tests/inspect_db.py .state/companion.sqlite3` 只读检查 SQLite。Electron 用户数据和单实例锁独立于 DSH Home，因此桌面验证需要独立 Windows 用户或 VM。

启动实际试用需新建数据目录、去掉 `--fixture`，并通过 `--persona` 提供初始人格，`--initial-profile` 可提供画像起稿。未提供画像时为空。Core 可独立用 `python -B core/main.py --database <新路径> --subject companion --initial-persona <用户设定>` 运行。启动器生成 SQLite v4 新库。现有 Phase 1 SQLite v3 在首次打开时事务升级。v2/v1 或陌生数据库仍会被拒绝。

## Phase 1 行为及范围

- `trustedOwnerProfile` 默认为 false。隔离启动器为专属于主人的本机 profile 配置该选项，使用宿主会话与原生 RPC 来源。RPC ID 用于入场和去重，单独使用它无法验证身份。未经信任的 profile、子 agent 和内部执行均无主人记忆工具权限。配置只适用于本机受控单主人 profile。
- Core 用本次会话、回合和实际读工具视图绑定证据。搜索结果仅预览，`original_read` 返回完整消息及有序上下文。证据可选择一个或多个已读片段，版本历史保存成员 ID，迟到消息不改变原引用。长片段可分次读取，现有对话上下文不自动作为证据。
- 原话可独立全域或范围搜索及分页，索引使用同一数据上的有界 DAG 查询。首版以字面关键词查原话和索引。新回合少量自动索引召回允许为空，通过原生上下文一次进入模型历史。画像与人格的固定快照按逻辑会话持久保存；对当前认知的修订通过工具回执读取。角色、索引历史和原话都不产生外部动作权限。
- 只保存真实用户入场记录和成功回合实际由宿主持久化的助手文本，排除推理、工具和纯合成/内部回合。顺序消费原生事件并在 Host flush 后原子保存已确认位置、当前回合所需数据及召回 ID/revision。恢复时直接读取 SQLite 状态，仅在状态欠缺时异步分页回补持久化事件。原 v3 会话首次初始化时也按页补建所需状态。没有宿主持久化副本的记录无法回放。源时间与 SQLite 摄取序各有职责。附件保存引用，不复制内容。原话记录不能证明用户已看到屏幕内容。
- 自动短笔记已退出产品路径。现有静态模块、通用的主会话 followup 和独立执行请求仍可验证。独立请求按本次原生 Session 和输入事件收集结果，成功或失败由 Core 保留终态回执。重启后可查已提交回执。后台有读写权限的认知任务、完整图重整、持续事件和例行批次在后续阶段。

阶段回退使用上一个代码提交和升级前的 v3 隔离数据库备份。退出测试 Host 后更换数据目录，保留 v4 副本用于定位问题。
