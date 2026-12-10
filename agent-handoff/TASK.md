# TASK

Task ID: REFACTOR-008 · Phase 2 Patch 1
Status: READY
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: 重连交易上限一致性修复

## 0. 本轮唯一目标

修复 Phase 2 已交付实现中，`memory_reconnect` 的边数上限与 `expected_nodes` 版本列表上限不一致的问题。只修复这一处契约，不扩展 Phase 2 功能，不进入 Phase 3。

基线：
- Phase 2 分支：`refactor-008-phase2`
- Phase 2 已审查提交：`7171909a93977b39ff70bf252574e09505d345f3`
- 交付记录：当前 `agent-handoff/RESULT.md` 中的 REFACTOR-008 · Phase 2 部分。

## 1. 已确认的问题

当前 `companion/core/graph.py`：

- `EDGE_LIMIT = 128`。
- `_edge_pairs()` 对 `remove` 和 `add` 两个列表分别允许最多 128 条边。
- `_apply_edges()` 允许 `remove | add` 的并集最多 `2 * EDGE_LIMIT = 256` 条边。
- `VERSION_LIMIT = 2 * EDGE_LIMIT + 32 = 288`，`_transaction()` 用它限制 `expected_nodes`。
- `reconnect()` 要求 `expected_nodes` 覆盖 remove/add 并集中每条边的全部端点。

因此，145 条互不共享端点的边（例如 73 条 remove + 72 条 add）符合当前两个边列表及交易边数限制，却需要 290 个节点版本条目，超过 288，导致本来被边数契约接受的请求无法通过节点版本校验。

这不是图语义或并发策略问题，而是输入规模契约不一致。

## 2. 修复要求

优先保留当前已实现的边交易能力，避免无必要地缩小已接受的请求范围：

- `remove` 最多 128 条。
- `add` 最多 128 条。
- 两者去重后的并集最多 256 条。
- `expected_nodes` 必须能覆盖上述最大边并集在端点完全不共享时所需的 512 个节点，并为现有其他结构操作保留合理余量。

可考虑将节点版本列表上限调整为至少 `4 * EDGE_LIMIT` 加必要余量（例如现有设计余量 32），或采用职责更清晰的独立常量。不要只放宽一个调用点而遗漏其他使用同一上限的路径。

同时：
- 保持每条边的端点、图 revision、节点 head revision 校验不变。
- 保持整笔 SQLite 事务、最终图无环检查、失败回滚语义不变。
- 不改变 merge、split、soft-delete、pin binding 的业务语义或各自独立的 incident-edge / binding 限制。
- 如果选择缩小边交易上限而不是扩大节点版本上限，必须说明理由，并在进入事务前用明确的参数错误拒绝超限组合；不能继续出现“边参数合法、节点版本列表却因同一交易规模而被拒绝”的隐式不一致。

## 3. 测试要求

在 `companion/tests/core_test.py` 增加回归测试，覆盖：

1. 构造互不共享端点的边，使 `remove` 与 `add` 各自不超过 128、并集超过 144 条；至少验证 145 条边所需的 290 个不同端点可以按选定契约正确处理，或在明确选择更小交易契约时被前置、明确地拒绝。
2. 验证边列表各自的上限仍然有效；超过上限时得到稳定、明确的参数错误。
3. 验证节点版本列表上限与最终允许的交易规模一致；不能在边列表和交易并集都合法时才因版本列表上限失败。
4. 对成功路径核对实际 removed / added 边和最终邻接；对失败路径确认事务回滚、图 revision 不变、原边仍在且新增边不存在。

测试应覆盖真正的端点数量边界，而不只是检查常量数值。可以用隔离 Core 进程和临时 SQLite 数据库，不触碰任何现有用户数据库。

## 4. 文档与回归

- 更新 `companion/README.md`，明确记录 reconnect 的 remove、add、交易并集和 expected_nodes 上限关系。
- 运行完整 Core 测试：
  `python -B companion/tests/core_test.py -v`
- 运行隔离 Host 回归：
  `$env:COMPANION_TEST_DSH = 'D:/ds_harness'`
  `$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'`
  `node companion/tests/verify-native.mjs`
- 执行相关 Python/Node 语法检查及 `git diff --check`。

本补丁没有 Adapter 或 IPC 变更时，不要为了形式而改动这些层；报告实际执行的命令和环境边界。

## 5. 范围与交付

- 只在 `refactor-008-phase2` 分支提交补丁，不合并 main，不修改旧系统或真实数据库。
- 不更改 SQLite schema version，不开始 Phase 3，不运行真实模型语义实验，不消耗主人真实模型额度。
- 提交后更新 `agent-handoff/RESULT.md`，说明问题根因、所选上限契约、修改文件、回归命令与结果、提交 SHA，以及未验证项。
- 完成后停止，等待 Chat 与主人复审。
