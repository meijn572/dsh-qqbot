# TASK

Task ID: REFACTOR-008 · Phase 5 Task 0
Status: REVIEW_REQUESTED · DESIGN ONLY · NO CODE CHANGES
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: 认知运行时整合方案审查与实施拆分

## 0. 本次任务是什么

本轮只做架构与工程可行性审查，不实现代码、不迁移数据库、不改动运行中的 Companion 数据，也不合并分支。请在 `agent-handoff/RESULT.md` 追加审查结论，给出建议的分阶段实施计划；等待 Chat 与主人确认后，才会发出实施任务。

- 仓库：`meijn572/dsh-qqbot`
- Phase 4 已验收基线分支：`refactor-008-phase4`
- Phase 4 基线提交：`d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c`
- Phase 5 方案分支：`refactor-008-phase5`（已从 Phase 4 基线创建）
- 当前 SQLite schema：v8
- 本阶段目标：把已经完成的 DAG、原话库、固定批次、自然语言探索入口、事务结算接入真实 DSH 会话，让新增经历整理成为持续认知成长的主路径。

Phase 4 已按主体通过签收。之前提到的 Session 唯一性不安排永久绑定补丁：要求是一个 Session 同一时间不能承载两个在途认知执行；每次执行默认新建自己的 Session；不要求 Session 一生只能对应一个 run。请在 Phase 5 Host 层评估并落实并发约束。

## 1. 已敲定的认知模型

### 1.1 DAG 是唯一正式认知记忆

- DAG 节点保存模型已经形成的认知：事实、事件、话题、判断、理解、情感，以及明确表达不确定性的潜在认识。
- 不确定不等于不能入 DAG。若一个观察本身有独立的未来检索价值，可以建立暂定索引，并在正文中诚实表达不确定性及证据边界。
- 不要求每个对话片段都建节点；优先复用、修订已有节点，避免索引碎片化。
- 不为本阶段新增潜在线索专用 Node 类型、字段、状态或评分。

### 1.2 DAG 有向边的语义

现有 parent → child 边统一表达**有意义的认知组织/导航关系**：

- 从 parent 出发，child 是值得沿此认知脉络进一步了解的更具体内容、组成部分、表现、展开或下级理解。
- 这不是严格的分类学、唯一话题归属或“child 的全部含义都被 parent 概括”的保证；一个节点可以有多个有意义的 parent，整体仍是 DAG。
- 不能仅因为两个节点相似、同属一个宽泛话题，或“可能有点关系”就直接连边。
- 如果模型已经形成一个有意义的共同抽象/上层理解，可以新建该上层节点，再分别连接两个下层节点。
- 如果只是怀疑存在联系但尚未理解，不建立猜测边；把待探索问题写入自然语言入口小本本。
- 不增加 edge type，不改变图结构。只更新模型使用规范、GUIDANCE、memory_link / memory_reconnect 描述及 README。

### 1.3 探索入口小本本不是 DAG 节点

现有 `exploration_entry` 表继续作为独立的自然语言小本本：

- 记录未来值得继续留意、尚未想清楚、需要新证据或重新审视的问题。
- 不要求精确关联 Node ID / Evidence ID；不解析自然语言中的引用。
- 不增加固定分类、重要性评分、置信度、算法标签或自动匹配。
- 保持 open / closed 和已有版本 CAS 生命周期。
- 它表达的是“未来值得继续关注什么”，DAG 表达的是“目前已经形成了什么认识”。
- 小本本应保持精炼。相关入口优先更新/合并已有内容，不要为每个弱信号新建一条。

## 2. 新增经历整理是长期认知成长的主路径

这是本阶段最重要的产品决定。

新增整理以 Phase 3 固定批次为入口，模型在处理新材料时可以检索 DAG 和历史原话。它不只是把新对话压缩成索引，而是利用新经历重新审视已有认识、潜在线索和画像。

### 2.1 每个新材料 Review 都要主动携带开放小本本

- 在 Review Session 开始分析批次之前，将当时所有 open 探索入口的完整自然语言内容作为认知提示提供给模型，而不是只告诉模型有一个可选的 entry_list 工具。
- 提供稳定的入口 ID、版本和内容；建立执行时的可重复快照或等价可靠机制。不要静默截断开放入口。若需分页/分片，必须能完整交付并明确告知是否还有后续页。
- 这些入口是注意力线索，不是待办清单：模型不必逐条处理，不应为“清空小本本”而强行得出结论。
- 模型可通过已有原话检索、DAG 搜索和读取查找历史证据、反例及上下文；不要求穷举所有历史。
- 对入口的修改仍通过 Review 的暂存工具，并与 DAG 修改及 Phase 3 cursor 在同一事务中结算。
- 入口在 Review 开始后被其他执行修改时，必须遵守版本 CAS；冲突时不覆盖新内容。
- 仅当模型实际考虑了某个入口，才可标记审视；仅仅随提示注入不等于已审视。

### 2.2 新材料发现潜在长期价值时，DAG 与小本本配合

当模型认为某段新经历可能体现一个有长期价值、但尚未充分确认的方面时：

1. 在 DAG 中创建或修订一个有独立未来检索价值的索引，明确写出当前观察及不确定性；附上实际读取的原话证据。
2. 同时在小本本创建或更新一条自然语言探索入口，记录未来值得观察的问题、需要什么新情境/证据、可能的反例或尚未解决之处。
3. 不要把同一段话复制两份：DAG 是当前观察/认识，小本本是未来探索方向。
4. 后续新批次携带该入口；当出现相关新证据时，模型再次检索历史、支持证据与反例，决定修订/合并 DAG 认识或继续保留不确定性。
5. 证据足以形成成熟认识时更新 DAG，并可关闭或改写相应入口；证据不足时允许保持开放。没有长期价值时两者都不必创建。

GUIDANCE 必须明确：**对于有长期潜力且以不确定性形式进入 DAG 的新认识，应同时考虑是否需要在探索入口中留下未来观察方向。** 不是每个 DAG 节点都必须配入口。

### 2.3 新增整理与长期探索的边界

- Phase 3 Review 负责处理新增原话的固定连续批次；完整交付批次成员后才能推进 cursor。允许零记忆修改，但不能跳过成员覆盖。
- Review 可以跨时期查询历史原话、DAG、画像、绑定和入口；它可以在新证据出现时处理潜在线索，不需要等独立长期回顾。
- 不要求每次 Review 穷举历史；模型根据当前材料、小本本和检索结果自主判断需要扩展到哪里。
- Phase 4 Exploration 能力保留为按需/有明确抓手时可调用的自主探索能力，但**不安排定期独立长期回顾，不做随机 DAG 抽样，不为没有线索的“全图漫游”建立调度器**。
- 如果未来模型在新增整理中形成了一个明确、值得跨话题深入的自然语言问题，可以考虑启动独立 Exploration；但这不是本阶段的定时常规任务，也不能被用来替代新材料 Review。

## 3. 新会话上下文初始化

现有 `Cognition.open_session` 已固定 personality / profile 的 ID 和 revision，并在 System Prompt 注入。保留这一原则，不在会话中途动态替换。

### 3.1 global 持续事件绑定

- 每个新的 Companion 管理会话建立时，冻结当时所有有效 `scope='global'` 的绑定及其节点 revision。
- 注入的只是绑定节点当前冻结 revision 的索引正文/入口内容，不注入完整证据、历史原话或所有相关节点；详细内容继续按需调用 memory_read / original_read。
- 注入位置是一次性的合成 **User Context Message**，不是 System Prompt。
- `contextual` 绑定不自动注入；人格/画像继续走固定 System Prompt。
- 不自动替模型挑“最高抽象节点”，也不尝试用算法证明某节点能代表其他节点。由模型通过 pin_set 明确选择哪些节点需要跨会话持续携带。
- 绑定在会话建立时冻结：后续 global pin 或节点 revision 改变不修改已有会话；新会话读取最新快照。
- 同样的会话重启/恢复不能重复注入；合成 Context Message 不得被记录为用户/助手原话，不得参与 Phase 3 cursor 或证据。
- 快照和注入状态必须可靠持久化。若 DSH 持久化与 Core 记录之间出现崩溃窗口，恢复时必须先检查原生 Session 事件，避免重复注入或静默丢失。
- 适用于前台 Owner Session 和内部 Review Session；若 Phase 4 Exploration 被显式启动，也遵循相同的会话初始化规则。

### 3.2 内部认知 Session 的人格画像

内部 Review Session 也需要建立该执行开始时的 personality / profile 固定快照，并把它们放入该 Session 的 System Prompt；不能因为它不是前台会话就完全失去主人背景。

注意：当前 `Cognition.open_session` 会拒绝已登记为 review/exploration 的执行 Session。请设计最小安全的执行 Session 上下文快照接口，不要把内部执行错误地登记成可接受前台工具的 owner session，也不要削弱 owner/session/run 信任边界。

### 3.3 Schema

当前为 SQLite v8。若上述会话级 global pin 快照/注入回执需要持久结构，可升至 v9：
- 迁移必须事务化、可重复验证且保留 v8 全部数据。
- 新库直接初始化最新 schema；v3→v4→…→v8→v9 连续迁移通过。
- 快照至少能确定 session、binding ID/version、node ID/revision 及注入/恢复状态。
- 具体表结构由工程龙按最小充分原则设计；不为每个 User Context 文本副本无意义地重复存储完整证据。

## 4. DSH Host：把 Phase 3 Review 真正运行起来

Phase 4 Core 已有 Review、Exploration、Entry、PlannedExecution 的读写/暂存/结算接口；当前 Adapter 的 `runInternal` 仍然禁止所有工具，只收集文本结果。Phase 5 首要执行工作是为 Phase 3 Review 建立受限的原生 DSH 执行模式。

### 4.1 Review Session

- 每个 Review Attempt 使用自己的原生 DSH Session；不占用主对话 Session，不阻塞主人继续聊天。
- Session 在途期间不得被另一个 Review/Exploration run 并发复用；不要求 Session 永久只绑定一个 run。默认每次执行新建 Session。
- Host 从 Core 获取可信 execution context，身份字段由 Host 保存并注入工具路由，绝不能让模型通过工具参数自行声明 owner/session/run。
- Review 模型可使用 Phase 3/4 已定义的受限读取能力：批次预览与材料交付、original_search/original_read、memory_search/memory_read、role_read/pin_read、entry_list/entry_read。
- 所有 DAG、Role、Pin 和 Entry 写入必须经过 review.tool 暂存，并在显式 confirm 后由可信 Host 终局成功触发 Core 原子结算。
- 仅允许 Review 白名单工具。禁止普通 owner 工具直写、Shell、QQ、任意插件、外部动作或其他不相关能力。
- Review Session 收到：任务目标与边界、固定批次信息、完整批次原话交付方式、开放小本本快照、人格画像快照、global 持续事件索引快照，以及工具/结算规则。
- 任务可以没有任何记忆修改；但若要成功推进 cursor，必须完整交付全部固定批次成员并显式确认。模型可在未确认前 defer/cancel。

### 4.2 Host 可信终局

- 模型的显式 confirm 只是确认暂存计划，不等于任务成功。
- 只有 Host 确认模型回合正常完成、DSH Session 已成功 flush/persist、身份仍有效、Core 所需材料/证据/版本/CAS 均有效时，才调用 review.finish(succeeded)。
- 取消、超时、崩溃、flush 失败、工具异常不能推进 cursor；未提交计划整体丢弃。
- 恢复时读取 Core 持久状态和原生 DSH Session 终局；未知终局应 abandoned，不猜测成功，不重复应用。
- 重复/迟到终局按已有 Core 幂等回执处理。
- 主会话继续捕获新消息；Review 的固定 batch/snapshot_through 不包含任务建立后新增的原话，留给下一批。
- 一个 Session 同时只能承载一个在途认知执行。不同时间的顺序执行不构成永久唯一性冲突。

## 5. 自主触发：只调度新增整理，不调度定期长期回顾

- 保留“系统提供提醒机会，模型决定是否开始/暂缓”的原则；不强制每次提醒都产出记忆。
- 唯一常规认知任务是有新增原话时的 Phase 3 Review。没有新材料时，不因开放入口而启动独立长期回顾。
- 系统可向可信 Owner 模型提供 review.candidate 的状态（empty/new_material/prepared/in_flight/retry）和上次整理状态；模型自主决定现在启动还是暂缓。
- 若模型决定启动，Host 负责 prepare 固定批次、创建独立 Review Session、绑定可信身份并后台执行。不得让模型直接传入 owner/session/run 身份。
- 不要每条用户消息都无条件创建 Review；需要有可配置的提醒/冷却机制或由模型自主调用的启动入口，避免高频重复唤醒。
- 主人尚未确定每日/每周频率；不要硬编码每日/每周。请在审查报告中提出最小可配置方案和建议默认值，等待主人确认后再实现具体默认节奏。
- 提供暂停/恢复和手动触发的最小 Host 控制能力；不要建立庞大的管理 UI。
- Phase 4 Exploration 不进入常规调度。未来若有明确入口/问题需要独立深入，可以由可信 Host 显式启动；不得随机抽样全图来制造任务。
- 不因模型 defer、零修改或暂时没有值得探索的事情而强行创建新的探索入口。

## 6. 本轮请工程龙重点审查的问题

请先阅读当前 Phase 4 的实际代码、DSH 原生 API 与现有隔离测试，再逐项回答：

1. 当前 Review 的 `review.describe/tool/material/acknowledge/evidence_view/confirm/finish` 如何最小接入真实内部 DSH Session？现有全禁工具 guard 应怎样安全替换为按执行类型白名单？
2. Review 的开放小本本快照应该由哪个 Core 方法提供、如何在 Session 初始化前可靠交付、如何避免静默截断/重复注入，同时保留 Entry version CAS 与真实审视语义？
3. 如何把当前 global pin 绑定快照注入每个新会话一次？前台与内部 Session 如何共用快照逻辑而不混淆 active owner session 与 cognitive execution session？
4. DSH 原生 Session 事件中，哪些事件/接口足以确认 turn completed、flush 成功、取消/中断和进程重启后的终局？哪些状态可能无法可靠判定？
5. 如何提供“模型自主决定启动/暂缓 Review”的最小入口，而不每条消息都启动、也不强制定时产出？请基于真实 DSH 工具/事件机制提出可实现方案。
6. DAG edge 语义应如何写进现有 GUIDANCE、tool descriptions 和 README，且不引入 edge type/schema 变更？
7. 是否需要 schema v9；若需要，给出最小表/字段、迁移和回滚策略。
8. 建议把 Phase 5 拆成哪些可以独立审查和验收的小任务？请标明依赖关系、最大风险和可先验证的最小端到端切片。

如果发现本方案中的两个目标互相冲突，请指出具体代码/API 证据和最小替代方案，不要默默改变产品语义。

## 7. 本轮禁止事项

- 不修改任何 `companion/**` 代码。
- 不修改 SQLite schema，不运行迁移。
- 不启动真实模型，不消耗真实模型额度。
- 不连接/操作真实 QQ 或用户生产数据库。
- 不合并、不修改 main、不改 Phase 4 已验收分支。
- 不实现定时独立长期回顾，不添加随机 DAG 抽样或语义评分算法。
- 不把 Exploration Entry 改成 DAG Node，不添加必填节点引用。
- 不改变 parent/child edge 的数据结构，不增加 edge type。
- 不削弱 owner、session、run、snapshot、证据或终局信任边界。

## 8. 审查交付

在 `agent-handoff/RESULT.md` 追加 `REFACTOR-008 · Phase 5 方案审查`，包括：

- 对本方案逐项可行性判断。
- 当前代码与 DSH API 的确切接缝/文件位置。
- 推荐的最小数据结构与 schema 迁移（若需要）。
- Review Session 的完整执行时序和工具白名单。
- Notebook 快照与 global pin 注入的可靠性方案。
- 自主触发方案及未决频率配置。
- Phase 5.1 / 5.2 / 5.3 等建议拆分、依赖和验收标准。
- 真实宿主能力边界、失败/取消/恢复风险。
- 任何需要主人进一步决定的产品问题。

完成后停止，等待 Chat 与主人审查；不得自行开始实现。
