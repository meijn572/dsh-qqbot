# TASK

Task ID: RETRIEVAL-024
Status: READY · IMPLEMENTATION AUTHORIZED (ISOLATED PROTOTYPE + OFFLINE VALIDATION ONLY)
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: Companion 双入口检索、自适应来源引用与 DAG 交付原型

## 0. 目标与本轮已确认的架构

主人已完成架构对齐。本轮将设计落成隔离原型，并用正确的交付口径重新验证。

核心原则：

1. **Query-to-Node 与 Query-to-Event 是两个独立检索入口。** 两种文本表示各自搜索，互相补充；索引可能没有保留原话中的某个词，原话也可能没有索引提炼出的概念。
2. **直接命中 Node：交付完整 Node + 该 Node 版本引用的全部原始对话范围。**
3. **DAG 扩展命中：交付完整 Node + 结构关系/发现路径，默认不自动恢复该 Node 的原话。** 主模型认为有必要时再按 Node ID + Revision 展开。
4. **Node 直接引用 Event 原始内容范围。** 不引入独立 Evidence Segment 或 Dialogue Span 实体。
5. **来源引用粒度自适应。** 支持连续多轮消息、单条完整消息、长消息内局部区间，以及同一 Node 跨多个会话的多个来源范围；不固定消息轮数或文本长度。
6. **共同来源关联使用两个独立比例，不加权合成，不增加绝对文本长度门槛，不预设阈值。**
7. 不增加通用 Mem2Mem Embedding/相似度评分。Query-to-Node 适当增加初始命中数量，再用确定性 DAG 关系补充潜在关联。

本轮只做隔离原型与离线验证，不接入默认自动召回，不修改生产数据或正式架构。

## 1. 基线、分支与 RETRIEVAL-023 的处理

- 研究基线：`refactor-013-retrieval-prototype`，提交 `22632da53ef818e0d4d7750823c094aa42294825`。
- 新实施分支：`refactor-014-retrieval-architecture`，从上述基线创建。
- 保留 `refactor-013-retrieval-prototype` 原样，不覆盖旧实验。
- 本轮代码放在独立目录，例如 `companion/experiments/retrieval_024/`。
- 可以复用 RETRIEVAL-023 的检索、图遍历、数据读取和测试工具，但必须先审查语义是否符合本任务。
- **RETRIEVAL-023 的 Token/效果比较不能作为本轮架构的验证结果。** 旧实验的直接命中没有按本任务交付完整 Node + 全部原话来源，图扩展也曾使用截短预览；它没有正确比较“直接命中附原话”与“图扩展只给完整 Node”。可以引用旧结果作为历史背景，但必须明确口径差异。

不得修改 main、既有试用分支、生产数据库、正式 Core 默认行为或通信 PR 的其他文件。

## 2. 数据模型与来源引用

### 2.1 只保留两个核心实体

- **Node**：经过整理的认知记忆，按 Revision 保存内容及其来源引用。
- **Event**：一条原始消息，保留原始文本、角色、时间、所属 Conversation 和稳定消息顺序。

Conversation 是会话容器，不等于 Event。一个 Conversation 包含多条 Event。

不新增以下持久化实体：
- Evidence Segment；
- Dialogue Span；
- 为 Node 两两关系专门建立的持久化关联实体。

### 2.2 Node 直接保存来源引用

Node 的每个 Revision 直接保存一个或多个来源引用。来源引用只是 Node 内的普通结构化字段，不是独立实体。

概念上需要表达：
- 所属 conversation_id；
- 连续范围的 start_event_id、end_event_id；
- 起始/结束消息内可选的文本 offset；
- 必要的稳定顺序或原文版本校验信息。

表达能力要求：

1. 多轮短消息：引用同一 Conversation 中连续的一段 Event 范围；范围中间的消息按原顺序保留，包括用户和助手消息。
2. 单条短消息：可以只引用该 Event。
3. 长消息：可以引用整条 Event，也可以引用其中一个或多个连续文本区间。
4. 跨会话认知：同一个 Node 可以保存多个来源引用，分别指向不同 Conversation。
5. 不规定固定轮数、字符数或 Token 数；范围应由语义完整性决定。
6. 同一 Event 中不连续的多个片段应保存为多个引用范围，不要为了合并而把中间无关文本塞进来。

若一个范围跨多条 Event，start_offset/end_offset 只用于限定首尾 Event 的边界；中间 Event 按完整原始消息恢复。若首尾为同一个 Event，则两个 offset 限定该消息内部范围。引用范围不得跨 Conversation。

Offset 必须使用稳定且一致的原文坐标单位，并在原始文本上定位；不要先规范化/改写文本再使用旧 offset。测试中文、标点、emoji 等 Unicode 内容。实际数据结构应先根据当前数据库审查后确定，不要照抄示意字段或贸然迁移生产 schema。

Node 的内容与 source_refs 必须绑定到同一个 Revision。历史 Revision 保留当时的来源引用，不能被新 Revision 的引用覆盖。

### 2.3 先审查现有存储

先检查当前 dialogue/Event、Conversation、Node、Revision 的真实 schema 和已有引用字段，明确：
- 一条 Event 是否对应一条原始消息；
- 消息顺序如何稳定确定；
- 现有 Node 来源引用能否表达多 Event 连续范围、长消息局部范围及跨会话多个范围；
- 历史 Revision 是否能独立保留来源引用。

本轮只在隔离原型中实现必要适配。若现有数据无法表达目标范围，报告缺口和最小迁移建议，不得自行修改正式数据库。

## 3. 两条独立的 Query 检索入口

### A. Query-to-Node

- 在 Node 内容上独立检索。
- 优先复用现有 BM25、Embedding 和融合实现；如实际只有部分实现，必须如实注明，不得把词面搜索称为完整混合检索。
- 比较 K=2、3、5，必要时增加更大 K。
- 保留原始排名、分数、检索来源和 Node Revision。

### B. Query-to-Event

- 在原始 Event 文本上独立检索，作为与 Node 索引并行的第二条入口。
- 理由是原话和整理后的 Node 是不同文本表示：Node 可能没有保留 Query 中的某个原词，原话搜索可能补回该命中；反过来也一样。
- 尽可能复用适用于原话语料的现有 BM25、Embedding/融合方法；若需要补建实验实现，明确记录实际使用的算法和限制。
- 返回真实原始 Event/匹配范围，保留角色、时间、Conversation 和消息顺序。
- 若长 Event 需要临时分块以便检索，分块只能是检索实现细节；结果必须映射回 Event ID + 原文 offset，不得创建持久化 Chunk/Evidence 实体。
- 保留独立排名、分数和来源。

### 两路结果约束

- 两路都执行，分别保留候选列表和原始排名。
- 不把 Node ID 与 Event ID 混入同一个排名列表，不把两路原始分数直接相加。
- 汇总交付时可以去重重复原话，但必须保留其来自 Node 检索、Event 检索或两者的来源标记。
- 不要把 Query-to-Event 的命中误称为 Node 直接命中。
- 不要求为了保留 Event 搜索而新增一套 Mem2Mem 语义评分。

## 4. DAG 多源扩展

以 Query-to-Node 的直接命中 Node 作为多源起点，使用有限、可解释的图导航。Event 搜索结果仍是独立直接检索结果；不要未经说明就把 Event ID 混成 Node 图遍历起点。

支持现有且有明确数据依据的关系：

1. 父子组织关系；
2. 共同父节点下的兄弟节点发现；
3. 有界多源 BFS；
4. 明确记录的 Revision 继承/修订关系；
5. 基于 Node source_refs 的共同原始来源发现。

保留每个图候选的：
- 起始 Node；
- 路径和方向；
- 关系类型；
- 深度；
- Node ID + Revision；
- 若多条路径发现同一 Node，保留有用路径，但 Node 正文只交付一次。

同一 Conversation 中不同且不重叠的 Event 不等于共同引用；仅 Conversation 相同不能直接建立共同来源关系。不要仅凭共同父节点、共享来源或图距离推断支持、反驳、因果、语义等价。

不增加 Jaccard、Adamic-Adar、PageRank、通用 Mem2Mem Embedding 或其他统一图评分器。

## 5. 共同来源重叠指标

Node A、Node B 可以分别引用多个 Event，也可以在同一 Event 内引用不同但部分重叠的文本区间。不能要求两个 Node 的引用完全相同。

计算前：
1. 按 Node Revision、Event ID 分组；
2. 分别合并同一 Node 在同一 Event 内自身相互重叠的区间；
3. 再计算两个 Node 的交集与并集；
4. 同一 Event 只计一次 Event 数，不能因多个区间重复计数。

保留两个独立指标：

### 指标一：Event 覆盖重叠率

设 A、B 引用的不同 Event ID 集合为 E_A、E_B；其中至少存在一个正长度文本区间交集的 Event 集合为 E_overlap：

`R_event = |E_overlap| / |E_A ∪ E_B|`

同时保留分子、分母的原始计数（共同重叠 Event 数 / Event 并集数），方便检查“只重叠一个 Event”还是“重叠多个 Event”。Event ID 相同但文本区间不相交，不计入 E_overlap。

### 指标二：文本重叠率

对双方引用的每个 Event 分别求区间交集长度与区间并集长度，再跨 Event 累加：

`R_text = 所有 Event 的交集文本长度之和 / 所有 Event 的并集文本长度之和`

长度使用来源 offset 所采用的同一原文坐标单位；不要对原文做会改变 offset 的规范化。

### 明确边界

- 不做加权综合分数；
- 不增加绝对文本长度/最小重叠长度检查；
- 不设置固定强弱关联阈值；
- 不因为只有一个 Event 重叠就自动标记为强关联；
- 只记录并展示两个比例及 Event 计数，先观察真实数据分布；
- 若极短片段造成异常高比例，视为上游 Node 生成或来源引用粒度问题，不在此处增加补丁。

这些指标只描述共同来源覆盖情况，不代表 Node 语义相关，也不代表支持/反驳关系。可用于发现和呈现候选路径，不得直接当作语义结论。

## 6. 交付规则：本任务最重要的验收点

### A. Query-to-Node 直接命中

每个直接命中 Node 交付：

**完整 Node 内容 + 该 Node 当前命中 Revision 引用的全部原始来源范围。**

- Node 正文不得截断或二次压缩。
- 恢复该 Revision 的全部 source_refs。
- 多 Event 范围按原顺序恢复消息，保留 user/assistant role、时间和 Conversation 信息。
- 长消息局部引用只恢复所引用的准确范围；必要时可以明确请求额外上下文，但不得默默扩大。
- 不以 Node 改写代替原始 Event。

### B. Query-to-Event 直接命中

交付真实原始 Event 或映射回 Event 的原文匹配范围，保留原始角色、时间和消息上下文。它独立于 Node 命中，不要求必须找到对应 Node 才能交付。

### C. DAG 扩展独有命中

交付：

**完整 Node 内容 + 必要的结构关系和发现路径。**

- 不截断 Node 内容；
- 不自动恢复该 Node 的 source_refs 原话；
- 不使用旧实验中的 56 字预览作为默认交付；
- 主模型判断值得深入时，可按 Node ID + Revision 请求按需恢复原话。

### D. 同一 Node 被多路发现

若同一 Node/Revision 同时被 Query-to-Node 和 DAG 发现：
- Node 正文只交付一次；
- 标记为直接命中；
- 保留所有有价值的 DAG 路径；
- 按直接命中规则附带全部来源原话。

### E. 原话去重

按 Event ID + 原文区间处理：
- 完全重复的区间只交付一次；
- 重叠区间合并为覆盖它们的区间，并保留每个 Node 对应的来源归属；
- 不连续区间分别保留，不填补中间无关内容；
- 若 Query-to-Event 与 Node source_refs 命中同一原话，原文只交付一次，但保留两路来源标记；
- 不能仅按 Event ID 去重并丢掉同一 Event 中其他有价值的不同区间。

## 7. 必须完成的离线对照

先复现 RETRIEVAL-023 可复用的旧基线，然后按本任务真实交付口径重新评估。

### 检索通道消融

1. 仅 Query-to-Node；
2. 仅 Query-to-Event；
3. 两条独立入口同时启用（候选列表和排名仍分开）。

重点检查两条通道各自独有的有效命中，以及两路合并后是否补回另一条通道漏掉的内容。特别构造/标注 Node 没保留 Query 原词、但原话包含该词的案例，以及反向案例。

### DAG 消融

1. Query-to-Node Top-K；
2. Top-K + 一跳结构扩展；
3. Top-K + 两跳多源 BFS；
4. Top-K + 共同来源重叠发现；
5. Top-K + 结构关系和共同来源扩展；
6. 比较更大的直接 K 与较小 K + DAG，在相同候选数量和相同 Token 预算下的增量价值。

### 正确交付口径

至少比较：
- 直接 Node：完整 Node + 全部来源原话；
- 直接 Event：原始 Event/命中范围；
- DAG 独有 Node：完整 Node + 路径，不自动给原话；
- DAG 按需展开：初始图交付 + 实际恢复的原话 + 展开开销。

不能再用“Node.text 对 DAG 短预览”代替本架构对照。

### 必须报告的指标

- Query-to-Node 独有召回和有效率；
- Query-to-Event 独有召回和有效率；
- 两路合并后的增量覆盖；
- 直接 Node 命中覆盖率；
- DAG 独有候选数量、有效候选数量、无关候选比例；
- DAG 候选与直接 Node/Event 搜索结果的重合情况；
- 共同来源两个重叠指标的分布、分子/分母计数及代表性案例；
- 初始交付 Token、按需展开 Token、最终累计 Token；
- Node 来源引用涉及的 Event 数量、原话长度分布；
- 相同候选数/Token 预算下，DAG 是否比增加直接 K 带来更有价值的增量；
- 多路径去重、重复原话去重和来源归属是否正确。

按引用涉及的 Event 数量、原话总 Token 长度等维度分层观察，尤其关注多条短 Event 组成的来源范围，以及单条长 Event 的局部引用。

如果没有真实模型实验，不得声称已经证明主模型回答质量或主动展开次数改善。真实模型 API 调用和在线额度消耗必须另行获得主人授权。

## 8. 自动化测试要求

至少覆盖：

- 一条 Node 引用多轮连续 Event；
- 一条 Node 引用单个完整 Event；
- 一条 Node 引用长 Event 内局部范围；
- 一个 Node 引用多个 Conversation 的多个范围；
- Revision 变更后旧版本来源引用保持不变；
- 用户/助手角色、时间和消息顺序恢复；
- 中文、标点、emoji 等 offset 边界；
- 两个 Node 在多个 Event 上有部分重叠但引用区间不完全相同；
- 只在一个 Event 上重叠；
- 同一 Event ID 但引用区间不重叠；
- 同一 Conversation 的不同 Event 不被误判为共同引用；
- 多区间合并、交集/并集长度和 Event 覆盖计数正确；
- 不做绝对长度门槛、不做加权分数；
- Query-to-Node 与 Query-to-Event 保持独立排名；
- 两路命中同一原话时只交付一次且保留来源；
- 直接 Node 命中给完整 Node + 全部原话；
- DAG 独有命中给完整 Node + 路径但不自动给原话；
- 按 Node ID + Revision 按需展开；
- 多源 BFS、环路防护、多个起点/路径合并、预算耗尽。

## 9. 安全、隐私与实现边界

- 所有原始对话、真实 Query、真实 Node/Event ID、向量、逐项标注和追踪记录留在本地。
- GitHub 只提交不含个人数据的代码、合成测试和脱敏汇总报告。
- 检索和图遍历只读，不写入用户记忆库。
- 不修改生产数据库 schema、main、既有试用分支、Core 默认行为、常驻提示词或正式工具语义。
- 不新增 Evidence Segment、Dialogue Span 或持久化 Node-to-Node 关系实体。
- 不新增通用 Mem2Mem 语义评分、Reranker 或模型训练。
- 不调用真实主模型 API，不消耗主人在线额度。
- 若现有数据/脚本不可访问或引用无法可靠恢复，先报告缺口，不得伪造实验数据。

## 10. 交付物与停止点

在 `refactor-014-retrieval-architecture` 提交：

1. 隔离原型代码和自动化测试；
2. 双入口检索、DAG 扩展、来源范围恢复和共同来源指标实现；
3. 脱敏研究报告，清楚说明数据集、算法实现、对照口径、失败案例和局限；
4. Query-to-Node / Query-to-Event / 两路合并的消融结果；
5. 正确交付规则下的直接检索、DAG 和按需展开成本对照；
6. 对后续是否值得接入 Companion 的建议；若证据不足，明确说明。

完成后更新通信分支 `agent-handoff/RESULT.md`，报告：
- Task ID；
- 新分支和提交 SHA；
- 测试命令与结果；
- 关键实验结果及数据限制；
- 未验证项；
- 是否建议进入下一阶段。

完成后停止，等待 Chat 和主人审查。不要合并 PR、不要修改 main、不要部署、不要自动开启真实模型试用。
