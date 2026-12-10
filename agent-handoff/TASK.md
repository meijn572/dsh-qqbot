# TASK

Task ID: REFACTOR-008 · Phase 2
Status: READY
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: DAG 自主探索、结构维护与持续绑定

## 0. 本轮唯一目标

在 Phase 1 + REFACTOR-009 已验收的基线上，完成 **DAG 自主探索与完整维护**：让 Agent 能够沿图任意深度探索、理解多父关系，并通过明确、可审计、原子化的结构操作维护节点、边和持续绑定。

本轮不是重写记忆系统，不改变 Phase 1 的原话、证据、revision、人格/画像快照语义，也不开始 Phase 3–5。

### 固定基线

- 基线分支：refactor-009-session-history
- 基线提交：3431318709736168b2a7fd6743bb33e111a1eeb0
- 实施分支：refactor-008-phase2（从上述提交创建）
- 当前 SQLite schema：v4；本轮若增表/字段，按事务迁移到 v5。
- DSH Desktop：0.2.1-rc.3；参考上游提交 1f81c047fc48fa190a683e469daa699857e9afe8。
- REFACTOR-009 已修复弃用 Session 历史读取；不得重新引入 snapshotEvents()、eventAt()、ownEvents() 或等价同步全量读取包装器。

开始前核验实际分支 HEAD、文件树、schema 和工具接口。所有开发与验证使用独立 worktree、隔离数据库和 Host fixture。

## 1. 已敲定的语义边界

### 1.1 普通 DAG 节点

- 节点代表可独立检索和维护的语义入口；节点 ID 稳定，正文通过 revision 演化。
- DAG 允许多根、多父、多层核心；边只表达组织关系，不自动代表证据或因果。
- 同一节点可以通过多条路径抵达；遍历结果按节点去重，但不能因此丢失读取直接父/子关系所需的信息。
- 历史 revision、原话证据成员和 related revision 必须保持可追溯。结构整理不能改写旧 revision 或冻结证据成员。
- 语义上的合并、拆分、是否保留弱信号由 Agent 判断；Core 只校验结构、权限、版本和事务，不按相似度阈值自动合并，也不后台自动重整。

### 1.2 人格/画像是独立受保护用途

- 现有 role_binding 继续唯一负责 personality、profile 两个受保护用途。
- 人格/画像节点不得被普通 DAG 的 merge、split、soft-delete、rebind 或 pin binding 操作绕过。
- 只能通过现有 role_revise / role_rollback 演化其正文与历史。
- 不把普通事件节点合并进人格/画像节点，也不把角色绑定与持续事件绑定混成一套表或权限。

### 1.3 持续上下文绑定（pin_binding）

这是 DAG 外部的轻量关系，不是 DAG 边，也不复制节点正文或证据。

最小语义字段：
- node_id：绑定到一个普通 DAG 节点的稳定 ID。
- scope：global 或 contextual。
- active：当前是否有效。

允许增加仅用于并发控制/审计的技术字段（例如 binding revision/version），但不得借机扩展成复杂规则引擎。此前没有敲定额外的 context_key、分类体系或自动匹配规则；本轮不要自行发明。若实现认为 contextual 缺少机器可判定的细节，应明确报告，不要偷偷添加字段或推断语义。

绑定生命周期：
- 可以创建、停用、重新激活；停用不删除节点，也不删除绑定历史。
- 绑定指向稳定 node_id，不冻结或复制正文；节点正文更新后仍指向该节点。
- 绑定对象只能是普通 DAG 节点，不能指向人格/画像受保护节点。
- 绑定用于仍会影响未来互动的事项，例如重要约定、未完成承诺、当前有效决策及其他持续影响事项；不是每个索引都应绑定。
- 遵循“最小充分入口”：按事项的现实影响选择足以提供入口的节点，不机械选择最高抽象节点。不同粒度的入口可以并存；不确定是否可被更高层节点充分覆盖时，保留具体节点，不由图算法自动提升或合并。
- Phase 2 只实现绑定数据、读取、启停和结构变更校验；**不在会话初始化注入绑定，也不做自动提醒**。注入索引入口、正文按需读取属于 Phase 5。

## 2. DAG 探索与读取

### 2.1 范围导航

- 完善 memory_search：支持从指定 root 向下探索后代、向上探索祖先，也支持全图检索；遍历不设固定层数截断。
- 多路径到达同一节点时去重；结果必须稳定排序，分页不能重复或漏项。
- 当前实现的递归 CTE 可能计算整个可达集合后才分页。本轮需要明确遍历预算，不能只限制返回条数而让一次请求无界扫描整张图。
- 达到单次预算时必须返回明确的 continuation/cursor；确认没有更多结果时才返回 exhausted。不能把“预算耗尽”伪装成“没有结果”。
- Cursor 绑定调用者、原查询条件、方向、root、图 revision 和稳定续读位置；图发生变化时明确报 cursor stale，要求重新开始。
- 保留当前 PAGE_LIMIT 等输入上限，并对节点数、遍历量和输出预览设合理上限。具体数值由实现根据现有 fixture 与性能测试提出并记录。

### 2.2 理解图的实际结构

Agent 不应只能看到“root 下有哪些后代”，还应能理解节点之间的直接组织关系。

- memory_read 应返回该节点的直接 parents / children（或提供等价、独立的邻接读取工具）。
- 读取结果应明确区分当前 head、指定历史 revision、节点是否已软删除，以及可用的绑定状态。
- 不要求每次读取递归展开整个子图；继续通过显式导航和分页逐步探索。
- 删除节点作为历史引用仍可按 ID 读取，不得把旧 ID 静默替换成新节点。

## 3. 结构维护操作

本轮需要补齐并测试：合并、拆分、软删除、重连，以及现有加边能力的完整冲突保护。

工具可采用清晰的专用操作（例如 memory_merge、memory_split、memory_soft_delete、memory_reconnect），也可采用有明确 discriminated schema 的结构化事务；不要做模型可随意拼装的 SQL/任意数据库 patch，也不要把所有操作塞进一个难以理解的万能工具。

### 3.1 所有结构交易的共同要求

- 每次交易显式提交 expected_graph_revision，以及所有受影响节点的期望 head revision；受影响绑定也必须提供期望 binding version/revision。
- 先校验调用者和 owner scope，再校验节点/绑定版本、受保护角色、目标去向和最终图结构。
- 最终图必须无环；禁止自环、跨 owner 操作和指向不存在节点的边。重复边应有确定、幂等的处理。
- 边、节点生命周期状态、相关 revision、证据引用和绑定迁移必须在同一个 SQLite 写事务内完成。
- 任一校验失败，整笔回滚；不能留下半条边、半个绑定迁移或孤立的新 revision。
- 冲突返回可供模型采取下一步的明确原因（例如 node revision stale、binding stale、graph changed、protected role、cycle、missing destination），不能只返回笼统失败。
- 不得静默替调用者选择目标节点、绑定去向或证据成员。

### 3.2 合并

- 合并必须明确指定一个现存 survivor/target 和一个或多个 source 节点。
- 调用者提供目标新正文、原因及其所依据的 source revisions；旧 source 的 revision 和证据永久保留可读。
- source 退役为软删除节点，并保留可追踪的 merged_into / replacement 指向；不得物理删除或复写旧 ID。
- source 的入边/出边如何重接到 target 必须按明确规则执行，并在最终图上检查环；重复边、自环的处理要确定并测试。
- source 上的每条 active pin binding 必须显式选择迁移到 target 或停用；不能因为节点合并就静默移动或丢弃绑定。若迁移后与 target 已有同 scope 绑定冲突，须有确定且可审计的合并结果。
- target 原有绑定保持不变，除非调用者显式提交对应变更。

### 3.3 拆分

- 拆分必须明确指定 source、期望 revision 和至少两个新节点的完整正文。
- 每个新节点的 evidence / related revision 由调用者明确提供；不得由 Core 按文本相似度或任意比例自动切割证据。
- source 是保留为上层 hub，还是退役为软删除节点，必须显式选择，不能由实现默认猜测。
- 原 source 的入边/出边如何分配给新节点必须显式给出；不能把所有边无差别复制到每个新节点。
- source 上的每条 active pin binding 必须明确保留在 source（仅当 source 仍 active）、迁移到一个或多个新节点，或停用。
- 保留 source 时，旧引用和 binding 继续有效；退役 source 时，旧引用仍可读，所有 active binding 必须迁移或停用。

### 3.4 软删除与重连

- 软删除保留节点 ID、全部 revision、evidence 和 related 引用；默认普通内容搜索/自动召回不再把它当 active 候选，按 ID 仍可读取历史。
- 软删除前必须显式处理其 active pin binding：迁移到有效节点或停用，不得保留指向 tombstone 的 active binding。
- 软删除不得偷偷级联删除相邻节点或其证据。边的移除/替代必须由明确的重连交易完成。
- memory_reconnect 在一个事务中明确移除/增加一组边，按最终图检查无环和端点状态；不能只检查每条新增边在旧图中是否安全。
- 节点重新启用（若实现支持）必须是显式操作，不能因重连自动复活；若本轮不支持复活，明确报告。

## 4. 持续绑定的工具和权限

- 至少提供绑定读取，以及创建/激活、停用、重新激活所需的明确工具能力。
- 每次绑定变更要求目标节点 head 和绑定版本的乐观并发校验；并发变化必须报冲突。
- 绑定不改变 DAG 的 parent/child，不成为 evidence，也不改变 role_binding。
- 普通节点 revision 更新不应意外重置绑定状态；绑定指向 node identity。
- 任何 merge / split / soft-delete 触及 active binding，都必须按 §3 显式处理。
- 本阶段不做启动时注入，不做自动筛选或自动推断绑定，不做提醒/调度。

## 5. SQLite 与接口演进

- 当前 schema v4。本轮新增 pin_binding、节点软删除/替代关系或其他必要字段时，更新到 v5。
- v4 → v5 必须事务迁移；新数据库直接创建 v5。保留已有 owner、dialogue、node、revision、evidence、edge、role_binding、session_snapshot、graph_state、capture projection、session_recall、internal_receipt 的内容与约束。
- 现有 v3 → v4 迁移路径必须继续工作；需要测试 v3 数据可顺序迁移至最新版本，不得静默跳过迁移或破坏现有会话投影。
- 不支持的旧版本/陌生数据库仍 fail-closed；不得接触旧生产数据库。
- Core 继续独立持有 SQLite；Adapter 只传可信调用信封和类型化业务参数，不把 owner、scope 或版本权限交给模型自行声明。
- 不改变 UTF-8 JSON-lines IPC，除非确有必要；如升级握手/协议版本，Adapter 与 Core 同步修改并测试。

## 6. 测试与验收

沿用隔离命令：

    # 在 companion 目录
    python -B tests/core_test.py -v
    $env:COMPANION_TEST_DSH = 'D:/ds_harness'
    $env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
    node tests/verify-native.mjs

至少新增以下 Core 测试：

1. 多根、多父、重复路径、长链/多层 DAG；向上/向下探索均能到达正确节点且不重复。
2. 深度探索分页、稳定顺序、预算耗尽后的 continuation、真正 exhausted；图变化后旧 cursor 明确失效。
3. 节点读取能展示直接 parents/children；历史 revision 和软删除节点仍可按 ID 读取。
4. 合并保留旧 ID/revisions/evidence，正确重接边、处理重复边、自环和环冲突；任一失败整笔回滚。
5. 拆分生成多个节点，证据/related 由输入明确指定，边按映射重接；保留 source 与退役 source 两种路径都验证。
6. 软删除不物理删除历史，不级联删除其他节点；默认搜索/召回排除 tombstone。
7. pin binding global/contextual 的创建、读取、停用、重新激活；绑定不创建 DAG 边、不复制正文，node revision 更新不重置绑定。
8. merge/split/delete 中 active binding 的迁移、停用、重复 scope 冲突及遗漏处理均 fail-closed。
9. role_binding 保护：人格/画像节点不能被普通 pin binding、merge、split、delete 或普通 revision 工具绕过。
10. 两个 Core 连接并发改同一 graph/node/binding 时，只有一个符合 expected revision 的交易提交；失败方不留下部分修改。
11. v4 → v5 迁移保留所有既有表数据；v3 → v4 → v5 顺序迁移也通过；不兼容数据库字节不变。

Host fixture 至少验证：
- 模型能用工具逐步探索多层/反向关系，读取 direct neighbors 和续页反馈。
- 模型收到明确的 stale/cycle/protected-role/binding 冲突后能重新读取，而不是假定交易成功。
- 结构操作工具 schema 可用，回执与 Core 结果一致。
- Phase 2 不会自动把 pin binding 注入 system prompt，不会启动后台提醒或批次任务。
- 原话、revision、证据、Session projection、内部任务隔离等 Phase 1 / REFACTOR-009 回归继续通过。

原 REFACTOR-008 计划还要求用少量真实模型样例观察三类材料：一段复述、一段新事实、一段弱信号，允许 Agent 选择复用、修订、新建或不操作，并记录实际行为。该项需单独隔离试验；**不得自动消耗主人真实模型额度或凭据**，先报告准备好的用例与预期观察点，等待主人批准后再执行。Fixture 通过不能冒充真实模型行为验收。

## 7. 明确不做的事情

- 不开始 Phase 3 固定批次、review_batch、摄取游标结算、整理回执或定期提醒候选。
- 不开始 Phase 4 的开放历史回顾流程或长期规律自动分析。
- 不开始 Phase 5 的持续绑定会话注入、自动提醒、宿主调度、内部工具白名单或 GUI 完整验收。
- 不增加 FTS、向量检索、自动相似合并、自动拆分、自动晋升核心节点或后台图重整。
- 不修改旧 main，不连接/迁移旧生产数据库，不触碰真实 QQ 或外部账户。
- 不自动合并分支或扩大 PR 范围。

## 8. 执行顺序与交付

1. 核验基线和当前实现，给出 v4→v5 schema 草案、遍历预算/游标方案，以及 merge/split/delete/reconnect 的具体输入输出和边界；若发现本任务语义互相冲突，先报告，不自行改写语义。
2. 先实现图探索、邻接读取和 pin binding 基础生命周期，补 Core 测试。
3. 实现原子结构操作；每类操作分别补 rollback、并发冲突、绑定迁移测试。
4. 更新 Adapter 工具描述/schema、native fixture、verify-native、inspect_db 和 README。
5. 运行完整 Core 与隔离 Host 回归，报告命令、输出和环境边界。
6. 在独立分支提交，保留阶段前 v4 隔离副本和回滚说明；完成后停止，等待 Chat 与主人审查，不自行进入 Phase 3。

交付必须包含：
- schema v5 与迁移说明；
- DAG 遍历/分页/预算契约；
- 每种结构操作的明确语义、参数、回执和失败原因；
- pin_binding 与 role_binding 的边界、生命周期和并发规则；
- 测试矩阵、命令、结果及未验证项；
- 提交 SHA、变更文件、回滚方式；
- 真实模型三类用例的准备情况，不得将 fixture 结果冒充真实模型验证。
