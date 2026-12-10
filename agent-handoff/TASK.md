# TASK

Task ID: REFACTOR-008 · Phase 3 Patch 1
Status: READY
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: 固定批次的材料快照高水位

## 0. 唯一目标与基线

补齐 Phase 3 的一个边界：同一逻辑批次在不同尝试/重试中，允许读取的原话范围必须稳定。批次成员已固定，但当前 review 的历史搜索、单条材料读取和证据视图没有共同的批次快照上限，重试可能看到批次建立后才摄取的新消息。

- 目标分支：`refactor-008-phase3`
- 基线提交：`c592064b6c452ae1672b8d630c81b76537cd9cac`
- 当前 schema：v6；本补丁新增持久字段时升级至 v7。
- 不改变 Phase 3 的批次成员、整理 cursor、暂存、原子结算和终态回执语义。

## 1. 要解决的具体问题

`review.prepare` 当前只冻结 `start_after`、`end_at` 和确切成员。当前 review 尝试中：

- `original_search` 经 `Memory.search` 搜索时，每次新查询都取当前 `max(dialogue.row_id)` 作为 fence。
- `review.material` 可以按任意 event_id 读取当前 dialogue 中的记录。
- `review.evidence_view` 可以从当前 dialogue 构造连续证据范围。

因此，批次建立后新摄取的消息可能被当前 attempt 或稍后的 retry 提前读到、用作证据，虽然它仍应属于下一批。这不是要求主会话暂停，也不是要在会话之间加锁，而是同一批次重试的一致性问题。

## 2. 已敲定的语义

### 2.1 两种范围继续分开

- **批次成员范围**：本轮必须完整交付、审视并结算的固定连续前缀，仍由 `start_after`、`end_at` 和 `review_member` 决定。
- **材料快照范围**：本轮允许搜索、读取和选作证据的原话范围。它包含批次成员，也允许扩读批次建立前已经存在的其他历史原话；但不包含批次建立之后才摄取的消息。

不得把二者混成同一个范围。历史扩读不扩大整理 cursor，也不增加本批次的必需覆盖成员。

### 2.2 快照时间点

在 `review.prepare` 创建新逻辑批次的同一 SQLite 写事务内，读取当时的全局最大摄取序号 `max(dialogue.row_id)`，持久化为该批次不可变的 `snapshot_through`。

- 使用全局摄取 row_id，而不是消息发生时间、会话 source_seq 或 source_index。
- 同一批次的所有 attempt 和 retry 复用同一个 `snapshot_through`，不能在 retry 时重新取当前 max。
- 批次建立后新捕获的消息，无论其 occurred_at_ms 多早，都在本批次快照之外。
- 下一个逻辑批次建立时会取得新的快照，因此这些消息仍能被正常整理。
- 不暂停主会话、不阻塞其他 Session、不使用全局读写锁。SQLite 现有短写事务只负责让 prepare 的成员与高水位原子确定。

### 2.3 普通对话不受影响

非 review 的前台 `original_search`、`original_read` 和正常记忆工具仍按原有规则工作，可以读取当前已捕获的原话。只有绑定到 review attempt 的读取使用批次 `snapshot_through`。不要把 review 限制泄漏到普通 Caller。

## 3. 实施要求

### 3.1 Schema v7

- 在 `review_batch` 增加非空、不可变的 `snapshot_through`，并保证 `snapshot_through >= end_at`。
- 新建批次时在同一写事务内读取 max row_id 并写入。
- `_batch` 可以按需返回该值用于诊断，但不要要求模型自己传入或决定 fence。
- v6→v7 事务迁移必须保留现有批次、成员、尝试、交付、暂存及回执。对于迁移前已经存在、无法还原历史创建时刻的批次，使用迁移事务时当前 max(row_id) 回填为一次明确的 legacy snapshot boundary，并在 README 说明；不得假装能恢复旧的创建时快照。
- 新数据库直接创建 v7；v3→v4→v5→v6→v7 连续迁移通过。陌生数据库仍 fail-closed。

### 3.2 将 fence 施加到所有 review 原话读取路径

Core 必须从可信 attempt/batch 解析快照值，不能接受模型提供的 fence 参数。

至少覆盖：

1. `Memory.search` 在 review Caller 下的初始查询 fence 固定为批次 `snapshot_through`；分页 cursor 继续携带同一 fence，不能因后来有新消息而改变。普通 Caller 仍使用原有动态查询 fence。
2. `review.material` 拒绝 `row_id > snapshot_through` 的 event_id；对快照内批次外历史仍允许完整读取和分片确认。
3. `review.evidence_view` 的两个端点及查询出的整个连续范围都必须在 `snapshot_through` 内。不得只检查端点而让范围中混入快照外消息。
4. 若 `Memory.read` 或其他原话读取路径可由 review attempt 使用，也必须执行同一 fence；若当前不向 review 暴露，明确记录不可达边界。
5. Evidence handle / FrozenEvidence 继续绑定具体 attempt 和 Caller。不得用普通会话创建的句柄绕过 review 快照，也不得跨 attempt 复用。
6. 确保 `review.page` 仍然只展示固定成员；快照外消息不能被误计为成员覆盖。批次外但快照内历史材料可作为证据，但不增加 `_missing` 的覆盖要求。

优先用可信 Caller 的内部上下文传递快照，而不是把 `snapshot_through` 加进模型工具参数。避免让 domains 层依赖 Review 的 SQL 实现；如采用 Caller 内部快照字段，应保证只能由 Review 根据数据库可信记录构造。

### 3.3 重试与读取一致性

- 新 attempt 继承逻辑批次原有 snapshot_through。
- 第一次尝试失败后新增消息，retry 的搜索、材料读取、证据范围仍然看不到新消息。
- 原有 attempt 的 search cursor 在同一 attempt 内分页时也固定同一个 fence。
- 不要求冻结 DAG 图或人格画像；现有 graph_revision、节点/绑定版本和冲突处理继续负责记忆状态并发。此补丁只冻结原话材料可见范围。
- 不新增并发锁、不暂停主会话、不改变 DSH Session 调度，不把本补丁扩成 Phase 5。

## 4. 测试要求

在 `companion/tests/core_test.py` 增加真实数据边界测试，至少覆盖：

1. 在 prepare 前已经存在、但因 BATCH_LIMIT 落在批次成员范围之外的历史消息，当前 attempt 仍可通过 review search/material 读取，并可在完整确认后作为证据。
2. prepare 后再 capture 一条新消息，其 occurred_at_ms 早于批次成员。当前 attempt 的 original_search 不返回它；review.material 拒绝它；evidence_view 不得把它包含在范围内。
3. 失败并结束第一次 attempt，再新增消息并对同一逻辑批次 start retry；retry 继承同一 snapshot_through，仍无法搜索、读取或引用新消息。
4. retry 完成旧批次后，下一批能正常包含该迟到消息；下一批新的 snapshot_through 扩大，消息可正常读取。
5. search cursor 在第一页之后新 capture 发生，续页仍使用同一快照，不出现快照外消息；普通前台 Caller 的搜索仍可看到新消息。
6. evidence_view 两端点在快照内但 source_seq 连续区间中存在快照外迟到消息时，不得把它混入；应返回快照内连续成员或明确拒绝不连续的证据范围。
7. 快照内历史材料可以被读取，但不增加本批次 `_missing` 覆盖数、不推进 cursor，除非固定成员本身完整交付并完成结算。
8. v6→v7 迁移覆盖已有 completed/pending batch、attempt、delivery、operation 与 receipt 数据；legacy snapshot 回填满足约束；v3→v4→v5→v6→v7 连续迁移通过。

检查 SQLite 实际行、attempt、delivery、evidence、cursor 和回执，不只检查返回值。

## 5. 回归、范围与交付

- 运行完整 Core：`python -B companion/tests/core_test.py -v`。
- 运行隔离 Host：设置 `COMPANION_TEST_DSH=D:/ds_harness`、`COMPANION_TEST_PYTHON=D:/python/python.exe` 后执行 `node companion/tests/verify-native.mjs`。
- 运行 Python/Node 语法检查、`git diff --check`，扫描弃用 Session 历史 API。
- 更新 `companion/README.md`，说明批次成员与材料快照的区别、快照建立点、迟到捕获处理及 v7 迁移行为。
- 仅在 `refactor-008-phase3` 提交；不合并 main，不进入 Phase 4/5，不接入真实 DSH 后台执行，不使用真实模型额度/真实 QQ/旧生产库。
- 更新 `agent-handoff/RESULT.md`，报告字段和迁移、各读取路径的 fence、retry 行为、全部测试、未验证项及提交 SHA。
- 完成后停止，等待 Chat 与主人独立复审。
