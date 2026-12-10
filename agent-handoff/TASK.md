# TASK

Task ID: REFACTOR-008 · Phase 4 Task 0
Status: READY · IMPLEMENTATION AUTHORIZED
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: 自然语言探索入口与长期认知回顾

## 0. 目标、基线与范围

Phase 1–3 及 Phase 3 Patch 1 已完成独立审查。主人已确认本任务的产品语义和设计方向，本轮直接实施，不需要另开方案审查。

- 基线分支：`refactor-008-phase3`
- 基线提交：`0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2`
- 实施分支：`refactor-008-phase4`（已从上述提交创建）
- 当前 SQLite schema：v7；本阶段新增持久结构升级至 v8。
- 主目标：让模型拥有自然语言探索入口，并能在独立长期回顾执行中自主选择方向、探索 DAG 与原话、形成/修订认知、维护入口。

核心产品原则：

**DAG 是唯一的正式认知记忆结构；探索入口是轻量自然语言导航，不是第二套记忆结构。**

不改 DAG Node/Edge/Role 的语义和结构，不给 Node 添加“潜在线索”“待回顾”等标记，不要求入口精确引用 Node 或 Evidence。模型可以在入口自然语言中提及相关内容，但系统不解析、不维护这些提及的引用关系。

本阶段实现 Core 能力、持久化、受控工具契约及确定性隔离测试。真实 DSH 独立 Session 的创建/唤醒、调度、真实终局/取消/flush 关联、工具白名单注册和结果投递仍属于 Phase 5。不要为此修改或绕过当前 Host 内部执行守卫。

## 1. Exploration Entry：自然语言探索入口

### 1.1 定位

入口是一枚认知探索书签，表达“这里有一件值得未来继续思考的事情”。它不是正式记忆、不是待办任务，也不是必须完成的工作。

入口集合是探索方向的有用线索，但不是完整全集：
- 有开放入口时，长期回顾可以阅读并自主选择。
- 没有入口时，模型仍可以自主从 DAG 或原话库发现探索方向。
- 不要求每个潜在线索都登记，也不要求每个入口最终都形成结论。
- 不把入口表变成第二套 DAG、候选记忆池、任务调度器或评分系统。

### 1.2 数据结构

新增独立的 `exploration_entry` 表。字段保持最小：
- 稳定 `id`
- 自然语言 `content`
- `status`：仅 `open` / `closed`
- `created_at`
- `updated_at`
- `last_reviewed_at`（可为空）
- 单调 `version`，用于并发修改 CAS

具体类型、时间单位、ID 格式由工程龙按现有代码规范决定。

明确禁止为了“完善结构”擅自增加：
- 必填 Node ID、Evidence ID、目标节点关系或反向索引
- 固定入口分类/类型、优先级、重要性分数、置信度、成熟度
- 算法生成的标签、自动排序分数、自动到期时间
- `in_progress` 状态、任务锁、强制处理次数
- 独立的回顾总结/报告正文

入口自然语言可以自由描述现象、疑问、为什么值得留意、可能的探索方向、支持与反例提示。字段不拆成固定模板，不要求模型按表格写作。

入口不是 Node，不要求完整 revision/evidence 历史。更新使用 version CAS 防止并发覆盖；关闭是软关闭，保留原记录和 ID，不物理删除。若关闭一个尚未有确定答案的入口，模型可以自行把“不确定但不值得继续追踪”的理由写进自然语言内容，但不强制增加单独 reason 字段。

### 1.3 生命周期与 API

支持：
- 创建开放入口
- 分页列出 open / closed（可支持 all）入口
- 读取单条入口
- 修改自然语言内容
- 关闭
- 重新开放
- 标记某入口已在一次成功回顾中实际审视

规则：
- 不提供 in-progress 状态；多个回顾执行不通过入口状态互相锁定。
- 仅在模型实际审视过入口且对应回顾成功结算时更新 `last_reviewed_at`。仅列出、选择、启动或中断不算审视完成。
- 已解决、失去意义、证据长期不足或不再值得占用注意力，都可以关闭；不要求必须得出确定结论。
- 关闭后可重新开放。关闭不等于删除。
- 更新/关闭/重开/标记审视都要求 expected version，冲突时返回当前版本并要求重新读取。
- 列表分页稳定、可续读；不按评分或模型外部推断的重要性排序。开放入口可以按稳定创建顺序提供。
- 不做自动合并、自动去重、自动失效或定期清理。入口语义的合并、编辑和生命周期判断交给模型。

### 1.4 入口的产生来源

至少支持两条真实写入路径：
1. Phase 3 新经历批次整理发现潜在长期规律或未来值得回顾的问题时，可以创建/修改/关闭入口。
2. Phase 4 长期回顾中，模型发现新的后续探索方向时，可以创建/修改入口。

不要求每次新经历整理都创建入口。零入口、零认知修改都是正常结果。入口创建与同一批次中的 DAG/画像/持续绑定修改必须处于 Phase 3 已有暂存与原子结算边界内，不能提前直接生效。

## 2. Long-term Retrospective：独立长期回顾

### 2.1 与 Phase 3 的边界

Phase 3 是新增材料整理：固定连续前缀、完整覆盖、推进唯一整理 cursor。

Phase 4 是长期回顾：从开放探索入口或模型自主发现的方向出发，跨时期检索 DAG 与原话，形成/修订长期认知。

长期回顾：
- 不创建 Phase 3 review_batch。
- 不要求穷举全部历史或所有开放入口。
- 不要求入口必须被选择或全部关闭。
- 不推进、不修改 Phase 3 的 review_cursor。
- 不因为浏览了原话或入口就自动算作整理了新增材料。
- 可以自主选择一个入口、组合多个相关入口，或完全不从入口表出发。
- 可以只探索而不修改任何记忆；可以创建新入口；可以把无确定答案但已不值得追踪的入口关闭。

### 2.2 独立执行身份与输入快照

长期回顾应由独立 DSH Session 承载，不能在普通主人对话上下文里假装隔离。DSH Session 天然隔离，不新增自制 SessionRuntime。

本阶段先实现 Core 的可信执行契约和隔离测试：
- 由私有受信 Host/Core 边界建立 exploration run，绑定 owner、独立 session_id、run_id。
- 普通模型工具参数不能自行声明或冒充这些身份。
- run 创建时记录当时全局原话摄取高水位 `snapshot_through`，以及用于提交 CAS 的 `graph_revision`。
- 同一 run 的所有 original search/read/evidence 读取使用同一个 snapshot fence；允许检索快照内任意历史，不存在固定 batch member/coverage 义务。
- run 创建后新捕获的原话不进入该 run 的搜索、读取或证据视图；下一次长期回顾可以取得更新的快照。
- 普通前台会话和 Phase 3 batch review 的读权限/快照规则不受污染。
- 若 DAG 在 run 期间被其他会话修改，结算时 graph revision CAS 失败，不能覆盖并发变更；需要重新读取并启动新 run。入口修改也使用各自 version CAS。
- 不为长期回顾引入全局锁或入口级 in-progress 锁。

真实 DSH Session 创建、唤醒、实际模型入模、Host terminal/cancel/flush 事件映射和后台调度留 Phase 5。Phase 4 用受控合成 Host 驱动验证同一 Core 信任边界，明确报告哪些只是 Core 证明、哪些尚未真实宿主验证。

### 2.3 探索工具与模型自主性

长期回顾上下文应能：
- 分页读取开放入口，也能按需读取关闭入口。
- 读取、修改、关闭、重新开放入口。
- 搜索/读取 DAG、节点历史、角色画像和原话。
- 通过已有记忆写操作创建、修订、连接、合并、拆分、软删除、修改角色/绑定等允许的认知对象。
- 在一次回顾中暂存上述 DAG 及入口变更，成功后统一提交。

不要把入口列表全部塞进系统提示词；提供分页和自然语言工具描述，让模型自己选择。没有入口也不应阻止探索。不要强制固定步骤、分类、评分、探索路径或必须产出。

原话证据必须来自该 run 实际读取且处于 snapshot_through 内的材料，并绑定可信 run/caller；搜索预览不自动成为证据。沿用现有 Memory/DAG/Role 工具语义，不发明第二套记忆操作语言。

### 2.4 暂存与原子结算

- 长期回顾中的 DAG 修改和探索入口修改先暂存，不直接正式生效。
- 只有显式完成意图、可信宿主终局成功、身份仍有效、原话快照/证据有效、graph revision 与各入口版本 CAS 均成立时，才提交。
- DAG 变更、入口创建/修改/关闭/重开/last_reviewed_at、成功机器回执在同一 SQLite 事务中提交。
- 任何校验失败整笔回滚；失败/取消/超时/进程中断不留下半成品，也不推进 Phase 3 cursor。
- 成功零修改可以正常完成并产生机器回执。若模型确实审视了入口，可只更新其 last_reviewed_at；若没有审视任何入口，也可以零操作完成。
- 提交后响应丢失/重复终局回调可查询原回执，不能重复应用。
- 不保存独立自然语言回顾报告。机器状态、run ID、snapshot、终态和幂等回执属于可靠执行元数据，不是第二份认知总结。
- 优先复用 Phase 3 的事务内 DAG 操作应用/验证逻辑，提取共享内部 helper；不要把 Phase 3 review_batch 的 batch_id/cursor 语义硬塞给长期回顾，也不要为了复用而把 batch_id 改成可空并破坏已验收状态机。可以建立最小独立 exploration_run/operation 持久状态，并复用相同的事务内 operation executor。

## 3. Schema 与集成

- 新 schema v8；v7→v8 事务迁移不丢失任何 Phase 1–3 表、DAG、原话、批次、尝试、交付、暂存和回执。
- 新数据库直接初始化 v8；v3→v4→v5→v6→v7→v8 连续迁移通过；陌生 schema fail-closed。
- Phase 3 review 的暂存操作允许使用 exploration entry 写操作，并在原有 batch settle 事务内统一应用。不得在 review.tool 调用时即时修改入口。
- Phase 4 long-term run 使用自己的执行范围和快照，不推进 Phase 3 cursor。
- 具体模块/表/接口名称由工程龙按当前代码选择最小清晰实现。优先保持 Core 无 DSH 依赖，Adapter 不复制业务逻辑。
- README 记录入口语义、状态、工具权限、两类回顾边界、事务与迁移行为。

## 4. 验收测试

### Exploration Entry
1. 创建、读取、分页、更新、关闭、重新开放，验证稳定 ID、状态、时间、version。
2. expected_version 冲突不会覆盖他人更新。
3. 分页续读稳定；open/closed 查询正确；关闭记录仍可读取和重新开放。
4. 不存在必填 Node/Evidence 引用、分类、评分、in_progress 或自动调度字段/逻辑。
5. 单纯列表/选择/中断不更新 last_reviewed_at；成功实际审视才更新。
6. 无入口时仍可启动长期探索；入口不是探索全集。

### Phase 3 Integration
7. 新经历批次中同时暂存 DAG 修改和入口 create/update/close，成功后同事务生效。
8. 故意让 DAG 校验失败，验证入口变更和 DAG 变更一起回滚，Phase 3 cursor 不推进。
9. 零产出批次不被迫创建入口；入口操作重放幂等。

### Long-term Retrospective
10. 可信独立 run 建立并绑定 owner/session/run，普通前台 Caller 和伪造身份不能读取私有入口/执行写入/提交。
11. run 的 original search/read/evidence 固定使用 snapshot_through；run 建立后新增消息不可见，快照内任意历史仍可检索；普通会话照常可见新消息。
12. 长期回顾可从一个入口、多入口或无入口开始；入口列表分页；模型选择由调用方决定，不由算法评分。
13. 可读取/探索 DAG 与原话，证据只能来自实际读取且在快照内的原话。
14. 暂存混合 DAG 与入口变更，确认后由合成可信宿主终局触发原子提交。
15. 在事务中途制造 DAG、入口版本、证据或权限冲突，验证全部回滚；并发前台修改不被覆盖。
16. 完成零修改；只标记入口已审视；关闭一个仍无确定答案但不再值得追踪的入口；关闭后重新开放。
17. 失败、取消、超时、进程重启、重复/迟到终局、丢失成功响应；确认无半成品、回执幂等、无入口锁残留。
18. 长期回顾不创建 Phase 3 batch、不推进 Phase 3 cursor；Phase 3 的固定批次/快照/重试测试继续通过。

### Migration / Regression
19. 全新 v8 初始化、v7→v8、v3→v4→v5→v6→v7→v8 连续迁移；保留所有既有数据。
20. 运行完整 Core 测试、隔离 Host 既有回归、Python/Node 语法检查、diff --check、弃用 API 扫描。隔离 Host 回归不得声称证明了真实 Phase 5 后台 Session。

## 5. 执行与交付

- 从基线提交在 `refactor-008-phase4` 独立 worktree 实施。
- 不修改 main，不合并，不触碰真实用户数据库/QQ，不使用真实模型额度。
- 先检查现有 Review、Memory、Graph、Cognition 的真实事务和工具接缝；如上述事务/身份边界无法闭合，报告证据和最小修正，不隐式降级为即时写入。
- 运行 `python -B companion/tests/core_test.py -v`。
- 运行隔离 Host：设置 `COMPANION_TEST_DSH=D:/ds_harness`、`COMPANION_TEST_PYTHON=D:/python/python.exe` 后执行 `node companion/tests/verify-native.mjs`。
- 执行相关语法/静态检查、`git diff --check`、迁移验证。
- 在 `agent-handoff/RESULT.md` 追加 REFACTOR-008 · Phase 4 交付，报告 schema、入口语义/API、Phase 3 原子集成、长期 run 身份与快照、事务与重放、逐项测试结果、未验证的真实 DSH/模型边界、回滚方案和提交 SHA。
- 完成后停止，等待 Chat 与主人独立审查；不进入 Phase 5。
