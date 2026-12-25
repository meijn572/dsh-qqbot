# TASK

Task ID: RETRIEVAL-029
Status: READY · PRODUCTION RETRIEVAL/DELIVERY IMPLEMENTATION
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: 将已评审的双入口检索、DAG 扩展与分层交付接入 Companion 实际对话

## 0. 本任务要交付什么

把 RETRIEVAL-024～028 中已经验证过的检索与交付原型，整理成 Companion Core + Adapter 的实际自动记忆召回链路。

**目标不是再做一轮离线算法研究，而是让每轮正常用户输入自动得到：直接 Node、独立原话命中、DAG 潜在关联，以及按预算去重后的模型可读材料。**

本任务完成后，普通对话不再依赖模型自己逐次调用 memory_search/original_search 才能获得第一批记忆；后端在主模型生成前自动完成检索和整理。模型仍可使用现有手动工具继续探索。

回答质量尚未通过真实模型盲测，因此本任务只负责正确实现、接入和测试，不得把离线覆盖率写成回答质量结论。

## 1. 基线、分支与必须先读的材料

- 基线分支：refactor-018-delivery-budget
- 基线提交：8aac6f881f8d3523840fea67f337da9dcdf8b645
- 实现分支：refactor-019-retrieval-delivery，从上述精确提交创建。
- 任务通信仍使用 agent-handoff/TASK.md 与 agent-handoff/RESULT.md。
- 不合并到 main，不部署，不修改用户正在使用的正式环境。

开始前必须阅读并对照：
1. companion/experiments/retrieval_024/README.md 及其 search/sources/delivery：双入口排名、原话来源恢复、DAG 路径与模型帧。
2. companion/experiments/retrieval_025/README.md 及 delivery/loop/state：跨轮可见性、增量交付、部分引用的承接标识。
3. companion/experiments/retrieval_028/README.md 及 delivery/test_budget：B25/B50 预算定义、Event-first 同名次顺序和封装成本。
4. 当前实际运行代码：companion/core/main.py、cognition.py、domains.py、graph.py、store.py、companion/adapter/index.mts、dialogue.mts。

注意：023～028 是隔离实验，不是生产模块。可以复用算法和测试思想，但必须针对当前 Core 的真实 schema、会话生命周期和宿主接口实现，不能把离线 Archive 当成生产数据库直接搬过去。

## 2. 最终架构（本任务按此实现，不再另造策略）

### 2.1 两条独立的直接检索入口

每次使用**当前新接纳的用户输入文本**作为 Query，同时执行两路检索：

**A. Node 检索（直接索引入口）**
- 在当前有效的普通记忆节点中检索，使用当前 head revision。
- 返回前 N 个直接命中 Node，初始默认 N=3。
- 每个直接命中 Node 都交付完整 Node 正文；同时把该 Node 当前 revision 所引用的原始对话范围加入原话候选池。
- 不能只给 Node 摘录或 350 字预览；Node 正文完整交付。

**B. Event 检索（独立原话入口）**
- 在原始 dialogue 消息中独立检索，不依赖 Node 命中，也不先经过 Node 反查。
- 返回前 E 条直接原话命中，初始默认 E=3。
- 命中以完整原始消息为交付单位，保留原始角色和必要时间信息。
- 这条入口必须保留：索引可能没有保留 Query 中的某个词，原话检索可能恰好命中该词；两路互补，不要合并成“先搜 Node、只从 Node 来源取原话”。

两路各自保留自己的排名与候选，不互相过滤。两路都使用同一个当前 Query。当前轮刚接纳的用户消息已经在上下文中，必须从 Event 检索候选中排除，避免把用户刚说的话再次召回占位。

### 2.2 检索排序

优先复用 RETRIEVAL-024 的已测实现：
- Node 和 Event 分别建立独立的 BM25 索引。
- 如当前运行环境已有可用的向量模型/Embedding Provider，则分别计算 Query→Node、Query→Event 的向量排名。
- 同一对象类型内，先取向量榜，再与 BM25 榜交替合并；重复项只保留第一次出现。Node 与 Event 仍是两条独立榜。
- BM25 参数与中文分析沿用 024：中文重叠双字，英文/数字词至少三字符，k1=1.2、b=0.65。
- 不做分数相加、额外 LLM rerank 或新的相关性分类器。

**向量能力边界：**先检查当前 Companion 运行环境是否已有本地 BGE-small-zh-v1.5 模型/缓存，或已配置且确实供本项目使用的 Embedding Provider。可复用已有能力，但不得自行下载大模型、添加 API Key、引入新的付费 Embedding 服务或在测试中发起外部请求。若当前环境没有可用向量能力：
1. 完成 BM25 路径及独立的 VectorProvider 接口；
2. 向量失败时明确降级为 BM25，不得阻断对话；
3. 在 RESULT 中明确标注“向量入口尚未启用”，说明需要什么配置/决策；
4. 不得宣称已完整复现 024 的混合检索。

### 2.3 本任务明确不采用的策略

- 每轮正常用户输入都检索，不加短句跳过规则。
- 不做 Query 置信度 Gate，不用置信度决定是否检索或减少交付。
- 不把 State、Hint、历史话题摘要拼进 Query；不额外调用模型生成话题或搜索提示。
- 不接入 RETRIEVAL-027 的独立 IDF 判断/阈值。BM25 内部正常使用 IDF 参与排序不受影响。
- 不做“模型先判断是否需要检索”的前置调用。
- 不实现 RETRIEVAL-028 的 C 按需展开方案。本轮选择预先交付预算，不增加工具往返和额外模型轮次。
- 不新建 EvidenceSegment 中间层，不从一条原话里抽一句另存为证据。

## 3. DAG 扩展流程

DAG 的职责是补充潜在关联，不替代直接检索，也不负责提供原话正文。

1. **起点只取直接 Node 命中。**Event 独立检索结果不作为 DAG 起点。
2. 对 N 个直接 Node 做有界图探索：
   - 父/子结构边最多两跳；通过“上行再下行”可发现兄弟节点。
   - 从直接起点额外检查共享原话来源关系及明确的 revision/related 关系。
   - 只有父/子结构边继续递归；共享来源和 revision/related 作为关系发现，不无限递归。
   - 多个起点按轮次公平扩展，保留不同路径，避免单个高连接节点吃光预算。
   - 阻止环路和回到路径上已有节点；同一 Node+Revision 只交付一次。
   - 初始最多扫描 512 次邻接/来源关系，最多新增 G=3 个图独有 Node。N/E/G 均做成配置项，初始默认 3/3/3。
3. 图独有 Node 交付完整 Node 正文和理解关系所需的最小路径；**不附带该图独有 Node 的原话**。
4. 如果某个图节点本身也在直接 Node 榜中，以直接命中处理：Node 正文只交付一次，其原话仍可进入直接 Node 来源候选池；图只补充尚未交付的关系路径。
5. 只读现有 DAG，不在检索时创建、修改或推断持久化边。

### 3.1 共享来源关系的计算

Node 的引用可能部分重叠，不要求两个 Node 引用完全相同的范围。先分别合并每个 Node 自己的引用，再计算两项指标：

- Event 重叠率：\(R_e=|E_A\cap E_B|/|E_A\cup E_B|\)。
- 文本重叠率：\(R_t=\text{重叠原文长度}/\text{原文并集长度}\)。

必须考虑重叠了多少个 Event，不能只记录“是否至少共享一个 Event”。不做绝对重叠长度检查；不设计加权综合分，不设固定阈值。两项指标先作为后台关系特征保留，观察真实数据分布后再决定是否需要强弱分档。共享来源只表示“存在共同引用来源”，不能被解释成两个 Node 语义相同、互相支持或存在因果关系。

当前 Core 的 evidence 以分组 Event ID 保存。实现时严格使用存储的成员及顺序，不得只拿起止消息重新扫描并把中间未引用消息填进来。不同组、不同会话和不连续区间必须保留边界。

## 4. 原话来源合并与 B25/B50 预算

### 4.1 原话候选从哪里来

原话候选只有两类：
- 直接 Node 命中所引用的原始 Event 范围；
- 独立 Event 检索命中的原始消息。

将两类候选合并后，按 Event ID 去重。一个 Event 即使同时被多个 Node 引用、又被 Event 榜直接命中，正文也只交付一份，但必须保留它与所有相关直接 Node 的归属关系。不同 Event 即使文本相同，也不能按文本内容去重。

每个 Event 是完整交付单位，不截断单条消息。Node 的一组引用可以由多条 Event 组成；预算不足时可以只交付其中一部分，但必须明确标记该来源组为“部分”，不能让模型误以为整组原话已经提供。非连续 Event 不能补齐中间消息。

### 4.2 候选顺序

沿用 RETRIEVAL-028 的顺序，避免同名次时 Node 来源挤掉独立原话入口：

对排名位置 i，先处理 Event 榜第 i 项，再处理 Node 榜第 i 项引用的原话；然后进入下一排名位置。Node 的多个来源按原始对话顺序展开。相同 Event ID 首次出现时决定其预算位置，后续只补充归属，不重复正文。

028 的次序复核值得作为实现依据：B25 下 Event-first 与 Node-first 成本只差约 100 Token，但 Event-first 覆盖为 31 个原话目标/63 个并集目标，Node-first 为 22/58。因此必须保留 Event-first 同名次顺序，不要随意改回 Node-first。

### 4.3 B25/B50 的准确含义

B25/B50 不是总 Prompt 的 25%/50%，也不是原话条数的 25%/50%。

对当前轮完整候选并集，分别序列化：
- B0：完整 Node 正文、图节点正文和必要关系，不包含原话正文；
- B100：同一帧再加入所有去重后的完整原话候选。

令完整原话增量为 tokens(B100) - tokens(B0)：
- B25：原话增量预算上限为该增量的 25%；
- B50：上限为该增量的 50%；
- B100：全部原话候选。

预算只限制原话材料，不裁剪 Node 正文或图节点正文。由于消息必须完整交付，实际比例允许略低于目标比例。按候选顺序逐项加入；遇到下一条完整消息会超预算时停止，不截断消息、不跳过它去挑后面较短的消息凑数。记录目标比例、实际 Token、实际比例和未交付数量。

将原话预算作为独立配置，至少支持 0.25、0.50、1.00。初次接入默认使用 B25 作为保守起点，但必须可配置为 B50/B100；这只是初始运行档，不代表已经证明 B25 的回答质量最优。

Token 计量必须基于实际模型帧序列化后的内容，包含角色、时间、来源归属和承接标识等模型可见字段，不能只数正文。优先复用 028 的 o200k_base 计量实现；如果当前运行时无法使用该 tokenizer，封装可替换的 TokenCounter，并在日志/报告中明确估算器名称与“估算值”属性，不得把近似值冒充服务端真实 Token 用量。不得调用模型 API 询问 Token 数。

## 5. 模型交付帧

每轮最终只注入一份自动记忆帧，建议使用紧凑、稳定、可读的结构：

- **直接 Node：**完整正文 + 实际已交付的来源归属。
- **直接原话：**完整消息文本、真实说话角色、必要时间。
- **图独有 Node：**完整正文 + 必要关系路径。
- **关系：**只保留模型理解关系所需的父/子、兄弟、共源、前版/后版等信息。
- **来源标记：**用短期模型可见句柄关联 Node、原话组和跨轮承接；句柄只在当前上下文代次有效。

严禁把以下后端字段发给模型：数据库 Node/Event ID、revision 数字、row_id、source_seq/source_index、字符偏移、BM25/向量分数、排名日志、扫描计数、校验摘要、内部游标和调试字段。它们可以留在 Core/Adapter 的内部 receipt 和日志中。

不要为了压缩而删除有用的 Node 正文、必要关系或原话归属。只做一次小型封装检查：核对 RETRIEVAL-028 中固定 Node 帧 29,783 Token（Node 正文 21,810，其他结构/封装 7,973）以及 B100 总帧 106,043 Token 中非正文开销 30,304，逐字段判断哪些对模型确有必要。只删除纯后端字段，不要求追求极限压缩，也不为此重做协议。

## 6. 跨轮去重与上下文可见性

必须把“检索到了”与“模型确实收到并仍能看到”分开。

每个 Session、每个上下文代次维护轻量 Exposure：
- 已实际交付的 Node+Revision；
- 已实际交付的关系路径；
- 已实际交付的 Event ID/原话范围；
- 原话组与模型可见短句柄之间的映射。

规则：
1. 已在当前上下文完整出现的同版 Node 正文不重复发送；若本轮发现新关系路径，只补新路径。Node revision 变化时按新版本交付。
2. 已在上下文出现的原话 Event 不重复发送。多个 Node 的引用重叠时，正文只交付一次，归属可以补充。
3. 如果某个来源组只交付了部分 Event，后续轮次只补缺失 Event，并用轻量标识说明它承接此前的哪一段，例如“承接 S1”。不需要给模型消息序号、数据库 ID 或字符偏移；也不要把缺失的两句话孤零零交付而不告诉模型它们与前文的关系。
4. 搜索预览、候选列表、未发送的计划、被取消的调用均不能登记为已交付。
5. 只有宿主确认记忆帧确实进入模型上下文后，才能提交 Exposure receipt。必须先调查并使用 DSH 当前真实可用的 Session/Surface 生命周期接口；不能在构造消息之前就把材料标记为已读。
6. 新 Session、Fork、上下文压缩/重建、surface replaceGeneration 变化、Host 重启，或任何无法确认旧材料仍可见的情况，都重置 Exposure。宁可重新交付一些材料，也不能因为错误去重而漏掉模型实际看不到的原话。
7. 不把持久化的 session_recall 当作新方案的唯一真相。旧字段/表保持兼容，不做无关删除或迁移。新 Exposure 可以先按 Session 在 Adapter 内存管理；重启后无法证明可见性就从空集合开始。

请特别测试“Node A 引用 Event 1–12，Node B 引用 Event 3–14”：A 已完整交付后，B 不应只把 13、14 当作毫无来历的孤立消息；必须通过轻量承接标识告诉模型它们接在之前的来源范围后面。压缩重置后则恢复完整的 3–14，不依赖摘要推断原话仍然可见。

## 7. 实际运行接入位置与执行顺序

当前 adapter/index.mts 在 agent/pre-step 中，对新接纳的主人输入调用 memory.suggest，然后注入 companion-recall 消息。本任务应把这个自动入口替换为新的完整检索交付流程，不能让旧 suggest 与新流程同时注入而造成重复。

目标顺序：

1. Host 接纳普通主人输入。
2. Adapter 确认真实 owner / Session / RPC 身份，排除重复 RPC。
3. dialogue.reconcile，确保当前输入已可靠捕获。
4. Core 建立本轮一致性快照：当前有效普通 Node head revisions、当前 graph_revision、当前 dialogue row_id 上界，并排除本轮刚接纳的 Event IDs。
5. 当前输入文本分别进入 Node 检索和 Event 检索。
6. 取得 N3 与 E3 两条独立直接榜。
7. 仅以 N3 为起点做有界 DAG 扩展，取得最多 G3 个图独有 Node。
8. 恢复 N3 的精确 evidence Event 组；合并 Node 来源与 E3 原话候选。
9. 计算共享来源 Re/Rt，合并重复 Event，保留归属和非连续边界。
10. 读取当前 Session Exposure，扣除已实际可见的 Node/关系/原话。
11. 按 B25/B50/B100 预算生成完整模型帧。
12. Adapter 注入一份隐藏的 companion-recall 消息。
13. 确认该消息进入本轮模型上下文后，提交 Exposure receipt。
14. 主模型正常生成回答。

触发范围必须严格：
- 仅真实接纳的普通主人用户输入触发；短句、表情也触发。
- 当前代码已有的 fresh/RPC 去重逻辑应复用。
- 不对 assistant 消息、工具结果、自动 follow-up、插件注入、唤醒、Review/Exploration 内部执行、subagent/side session 或非 owner 输入触发。
- Review 和 Exploration 的现有流程不在本任务重构范围内。
- 手动 memory_search、memory_read、original_search、original_read 保持可用，语义不变。
- 检索/向量服务故障不能阻断普通对话；记录错误并安全降级，不能注入半截或结构损坏的帧。
- 全流程不增加模型调用，不把后端检索拆成多轮模型工具调用。

## 8. Core 数据、安全与性能要求

- 只查询当前 owner 的 Companion 数据。当前数据库已有 owner 隔离，必须继续沿用。
- Node 检索只看未软删除的普通节点当前 head revision；排除 personality/profile role nodes。
- Event 检索只读当前 owner 的 dialogue，按冻结的 row_id 上界工作；不读取快照之后新增的消息。
- evidence 必须按当前 Node revision 精确读取，严格尊重每个 segment 内实际存储的 Event ID 列表和顺序。不能用起止 ID 重新填充中间消息。
- 读取 Node、Event、edge 和 graph_revision 应使用同一一致性快照，避免一次检索混用不同版本。
- 检查 evidence(event_id, node_id, revision, segment, position) 反查是否有合适索引；如缺失，可增加最小必要的 SQLite 索引及对应 schema migration。不要新增 EvidenceSegment 表或改变证据语义。
- BM25/向量索引不能每轮全量重建。使用缓存/增量更新，并明确失效条件：新 dialogue、Node revision 更新、Node 软删除、图结构变化、模型版本变化。向量缓存键必须包含模型版本与内容身份。
- 不允许为了本任务把所有历史原话反复发给模型，也不允许每轮重新请求全部历史 Embedding。
- 不修改记忆写入、Review 结算、人格/画像、State 语义、DAG 持久化关系或现有数据内容。

## 9. 测试要求

必须在临时真实 Companion schema/SQLite 数据库上做 Core + Adapter 集成测试；不能只测试离线 Archive。

至少覆盖：

**检索**
- Node 与 Event 两路独立执行；Event 命中不依赖 Node。
- BM25/vector 排名交替、去重、并列稳定性；向量不可用/报错时 BM25 降级。
- 当前输入 Event 排除，避免自命中。
- 只检索 active ordinary head revision，排除软删除和 role nodes。
- N/E/G 上限与图遍历深度、扫描上限。

**DAG**
- 父子两跳、兄弟路径、多起点轮询、多个路径合并、环路保护。
- 共源关系部分重叠，不要求完全相同引用；正确计算 Re 与 Rt。
- 不做绝对长度门槛、加权综合分或固定阈值。
- 图独有 Node 不带原话；直接命中 Node 与图路径重合时不重复正文。

**原话与预算**
- 一个 Event 被多个 Node 引用、又被 Event 榜命中时只发送一份正文，保留多个归属。
- 同一 Event 的重叠引用合并；不连续范围不填空。
- Event-first 同名次顺序。
- B0/B25/B50/B100 预算计算；完整消息边界；超限停止，不截断、不跳项。
- 多 Event 来源组部分交付时明确标“部分”。

**跨轮**
- A 引用 1–12、B 引用 3–14 的承接案例。
- 已完整可见 Node/Event 不重复；新 revision、新关系和缺失 Event 能补发。
- 新 Session、Fork、压缩、surface replacement、Host restart 重置。
- 取消/失败/未真正进入模型上下文的帧不登记为已交付。
- 不能证明可见性时保守重发。

**协议与回归**
- 模型帧中不存在数据库 ID、row_id、序号、偏移、排名分数、校验字段和调试字段。
- 手动搜索/读取工具保持原行为。
- Review/Exploration、记忆写入和现有回归测试不受影响。
- 不调用在线主模型，不消耗 ChatGPT/Codex 订阅额度，不产生新的付费 API/Embedding 调用。

## 10. 交付物与完成标准

在实现分支提交代码，并新增一份简明但完整的 companion/RETRIEVAL-IMPLEMENTATION.md，说明：
- 实际模块与调用链；
- 两路检索、融合、DAG 扩展的精确流程；
- N/E/G 和原话预算配置项、默认值；
- B25/B50 的计算口径与实际估算器；
- Event/Node/关系的模型帧示例（必须使用合成数据）；
- Exposure 的确认、去重与重置机制；
- Embedding Provider 当前是否可用、是否启用及降级行为；
- 数据库 migration（如有）、索引刷新与性能数据；
- 测试命令、通过结果和未完成事项。

更新 agent-handoff/RESULT.md，注明 Task ID、实现分支、基线 SHA、最终提交 SHA、测试结果、向量能力状态、未解决问题。

**完成标准：**真实 Core + Adapter 自动链路可运行；每轮普通主人输入只触发一次；两路独立检索、DAG 扩展、原话预算、跨轮可见性和去重均有自动化测试；手动工具和现有功能无回归。

只提交实现分支，不合并、不部署。完成后停止，等待 Chat 与主人审查。若向量运行环境、Host 可见性确认接口或其他关键依赖无法安全确认，先完成不依赖它的部分，并在 RESULT 中明确阻塞点与证据，不得自行猜测、引入新付费服务或宣称全部完成。
