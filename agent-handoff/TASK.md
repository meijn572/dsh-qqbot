# TASK

Task ID: RETRIEVAL-030
Status: READY · ORIGINAL-MATERIAL LIMITS + LIGHTWEIGHT BGE WARM-UP
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: 给 RETRIEVAL-029 补上原话数量与 Token 双上限，修正 BGE 历史向量预热方式，并完成轻量测试

## 0. 本任务要做什么

RETRIEVAL-029 已经把自动 Node / Event 双入口检索、DAG 扩展、原话交付和跨轮去重接入 Companion。现在不重做架构，只补两个实际运行问题：

1. 一次检索可能从多个 Node 的 evidence 中找到很多原话。即使只交付其中 25%，绝对数量仍可能很大。因此需要限制“本轮最多考虑多少条原话”，并增加独立的原话 Token 硬上限。
2. 当前 BGE 向量预热在每次用户检索时最多计算 8 条历史记录；只要还有记录没算完，就不返回该索引的向量排名。历史数据多时，必须等很多轮聊天才能用上向量，而且计算工作被放在用户请求路径上。应改为后台预热；预热期间正常使用 BM25，不阻塞对话。

本任务只做轻量工程修正和小规模测试。**不升级 Embedding 模型，不引入向量数据库，不重做检索算法，不进行大规模回答质量研究。**

## 1. 基线、分支与保护范围

- 基线分支：refactor-019-retrieval-delivery
- 基线提交：48eebdee599106f1a1cee82dc8e966d2c13a82f7
- 实现分支：refactor-020-retrieval-bounds-bge（已从上述精确提交创建）
- 任务通信仍使用 agent-handoff/TASK.md 与 agent-handoff/RESULT.md。
- 先阅读 RETRIEVAL-029 的实现报告及当前代码，特别是：
  - companion/core/retrieval.py
  - companion/core/recall_frame.py
  - companion/core/local_bge.py
  - companion/core/main.py
  - companion/adapter/index.mts
  - companion/adapter/core-process.mts
  - companion/tests/retrieval_test.py
  - companion/experiments/retrieval_028/README.md 与 replay.py
- 不合并 main，不部署，不连接或修改正式运行中的记忆数据库。
- 不修改记忆写入、Review、State、DAG 持久化语义和手动搜索工具。

## 2. 原话候选数量上限 + Token 硬上限

### 2.1 先明确限制对象

当前 N=3、E=3、G=3 的含义不变：
- N3：最多三个直接命中的 Node。
- E3：最多三条独立命中的原始 Event。
- G3：最多三个 DAG 扩展出来的图独有 Node。

**新增的 K 不是替代 N/E/G，也不是改变检索排名。它只限制 N3 的 evidence 来源与 E3 独立命中合并后，最终形成的原话候选池。**

一个 Node 可以引用很多 Event；三个 Node 的来源合并后也可能有几十甚至上百条。新增限制专门控制这部分。

### 2.2 候选池生成顺序

严格沿用 RETRIEVAL-028 已验证的 Event-first 顺序：

1. 按直接检索排名位置 i 处理。
2. 先加入 Event 榜第 i 条独立命中。
3. 再加入 Node 榜第 i 个 Node 所引用的原话 Event，Node 内部按原始对话顺序。
4. 进入下一个排名位置。
5. 合并过程中按 Event ID 去重；同一 Event 被多个 Node 引用或同时被 Event 榜命中，只占一个候选名额，但保留全部 Node 来源归属。
6. 不同 Event 即使文本完全相同，也仍是两个候选。
7. 按上述顺序，最多保留 K 个不同 Event ID。达到 K 后不再增加新的 Event，但仍需扫描后续来源，把它们对已入选 Event 的额外归属补齐。

K 限制的是“不同的完整原始消息条数”，不是 Node 数、引用组数、文本字符数或 Event 区间数。

### 2.3 默认值与配置

新增两个独立配置，Core 和 Host 均可设置，并有清楚的日志/诊断输出：

- originalCandidateLimit：原话候选数量上限，初始默认 32 条。
- originalTokenCap：本轮新增原话材料的 Token 硬上限，初始默认 4096 Token。

这两个值必须可配置，且允许用户显式设为 0（0 表示不自动交付原话）。校验拒绝负数和不合理类型。

32 和 4096 是首次实测前的保守工程护栏，不是已经证明的最优值。实现前先用 RETRIEVAL-028 的冻结题集统计每题去重后的原话候选条数、Token 增量分布（至少 P50/P95/最大值），确认这两个默认值是否会大量截掉普通案例。如果现有题集明显不合适，可以调整默认值，但必须在 RESULT 中说明数据依据；不要为了选参数另开大规模研究。

### 2.4 B25/B50 与硬上限的准确关系

先按 2.2 的顺序合并、去重并截断到 K，得到本轮最终候选池 C_K。

- B0：完整直接 Node、图独有 Node 和必要关系，不包含本轮新交付的原话。
- B100_K：在 B0 上加入 C_K 中全部完整原话及其必要角色、时间、来源归属。
- candidateDelta = tokens(B100_K) - tokens(B0)。

本轮原话 Token 预算为：

    min(originalBudget × candidateDelta, originalTokenCap)

其中 originalBudget 仍为 0 / 0.25 / 0.50 / 1.00，默认 0.25。

注意：
- 这里的 25% 是“本轮 K 截断后的完整原话候选增量”的 25%，不是整个 Prompt、上下文窗口、Node 内容或历史总库的 25%。
- originalTokenCap 是每轮独立的绝对上限，只限制新增原话及其模型可见封装，不限制 B0 中的 Node 正文和 DAG 关系。
- Token 计量必须使用最终序列化模型帧的增量，包含角色、时间、来源标记和必要出处字段；不能只计算原话正文。
- B100_K 表示 K 截断后的全部候选；如果仍超过硬上限，实际交付仍受硬上限约束。因此 ratio=1 也不代表可以突破 K 或 Token 硬上限。
- 保留完整 Event 交付原则：不截断单条原话，不跳过当前超限消息去挑后面的短消息凑预算。遇到第一条完整消息放不下就停止。
- 如果 K 截断或 Token 预算导致一个 Node 的引用组只交付了一部分，必须明确标记“部分”，保留 Event 原始顺序和非连续边界，不得把未交付部分伪装成完整引用。
- 图独有 Node 不因此获得原话；只有直接 Node 来源和独立 Event 命中可以进入候选池。

### 2.5 需要的测试

- K 统计去重后的 Event ID；同一 Event 多来源只占一个名额，归属仍完整。
- 相同文本但不同 Event ID 占两个名额。
- K 在 Event-first 合并后生效；不改变 N3/E3/G3 检索结果和排名。
- K 截断后的来源组正确标记“部分”，不补齐区间中未引用的 Event。
- B25/B50/B100 均受 originalTokenCap 约束；B0 的 Node 正文和关系不受影响。
- 硬上限计入完整模型可见封装，不只计正文。
- 第一条消息超限时停止，不截断、不跳项；后续轮次仍可在上下文状态变化后按原规则补交。
- originalCandidateLimit=0 或 originalTokenCap=0 时不交付原话，但 Node / DAG 正文仍正常交付。
- 现有跨轮去重、承接标识和 Exposure 回执不回归。

## 3. BGE 历史向量预热改造

### 3.1 当前问题

当前 retrieval.py 的 Index.vector() 在每次用户检索中最多计算 8 条尚无向量的历史文本；如果仍有未计算项，就返回 None，导致该索引本轮完全没有向量排名，只能使用 BM25。向量暂存在进程内存，进程重启后会重新计算。

这意味着用户聊天请求承担了历史向量构建工作；历史记录越多，向量检索越久不能启用。

### 3.2 本轮目标流程

只在用户已经显式配置现有本地模型目录 COMPANION_BGE_DIR 时启用。没有配置时保持当前行为：BGE 不加载、不预热，BM25 正常运行。

配置了模型时，采用以下流程：

1. Core 建立/刷新当前 owner 的 Node 与 Event 检索索引后，把尚未计算向量的（稳定对象键、模型版本、文本快照）加入后台预热队列。
2. 后台 worker 分批计算历史 Node/Event 的向量；每批处理后让出执行时间，避免长时间占满用户请求路径。
3. worker 只使用已从一致性快照取得的不可变文本和对象键，不得在后台线程中复用 SQLite 主连接或自行读取数据库。
4. 普通用户请求不再负责“每轮最多算 8 条历史向量”。用户请求只使用当前已经准备好的向量；未准备好的对象仍可由 BM25 命中。
5. 预热期间 BM25 始终完整可用，不能等待 BGE，也不能因向量未准备好阻塞或延迟正常回答。
6. 对于已经有向量的对象继续使用向量排名；新 Event、新 Node revision 在后台增量排队计算。新对象尚未准备好时，BM25 仍覆盖它们。
7. 模型版本变化时，旧版本向量不得与新版本混用；清空或隔离旧缓存并重新预热。
8. Node revision 更新、Node 删除、Event 索引变化时，正确新增或移除对应向量任务，不能把旧 revision 的向量用于新正文。
9. 后台 worker 的异常只影响向量能力，记录一次清晰错误并降级 BM25；不能影响 Core 或对话。
10. Core 关闭时，worker 能安全停止；不得遗留阻止进程退出的线程。

本轮允许继续使用现有内存向量缓存。**不要求持久化向量、不引入 FAISS/HNSW、不新增向量数据库、不新增数据库迁移。** 进程重启后重新预热可以接受，但必须在报告中说明这一点。

向量结果只覆盖已经完成编码的对象；未编码对象仍会进入 BM25 榜。请在诊断信息中区分：
- BGE 未配置 / disabled；
- 正在预热 / warming，并显示待处理数量；
- 已完成当前快照的预热 / ready；
- 加载或编码失败 / failed。

可以按现有设计把向量榜与 BM25 榜交替合并，不做分数相加或 LLM rerank。预热未完成时，不得宣称已经获得全库完整向量召回。

### 3.3 查询文本保护

当前 BGE query encoder 会添加固定的检索指令前缀。如果用户只发 😂、标点或空白，仍可能生成一个由前缀主导的非空向量，造成无意义的语义召回。

增加轻量判断：如果 Query 不包含可检索的中文、英文或数字内容，则不计算 Query 向量；BM25 对空词查询自然返回空结果，不触发 DAG 扩展。不要因为这个判断跳过整套正常用户输入接纳流程，也不要额外调用模型。

### 3.4 BGE 测试范围

- 只测试现有 BGE-small-zh-v1.5，不换更大模型。
- 先检查本机/当前开发环境是否已经有被项目认可的模型文件和依赖。
- 不下载模型、不访问模型网站、不添加 API Key、不调用付费 Embedding API。
- 如果模型文件可用，做小规模 smoke test：模型能加载、输出维度稳定、向量有限且可归一化、Query 与文档使用一致模型版本；挑少量合成句子检查基本语义排序。
- 如果模型文件不可用，使用 fake VectorProvider 覆盖 worker、缓存、版本隔离、失败降级等自动化测试，并在 RESULT 明确写“真实 BGE 模型未在当前环境启用”，不能假称真实模型测试通过。
- 测试证明的是接线和基本可用性，不是 BGE 的中文检索效果已经达到上线要求。

### 3.5 后台预热测试

- 证明启动/索引刷新后，预热在后台推进，不需要用户连续发消息。
- 证明用户请求不会等待整库向量构建；预热期间 BM25 能立即返回正常结果。
- 证明已编码对象可以参与向量排名，未编码对象仍可通过 BM25 被找到。
- 证明新 Event 和新 Node revision 会增量入队，删除/替换不会留下可用的旧向量。
- 证明模型版本变化会隔离旧向量并重新预热。
- 证明 Emoji-only、标点、空白 Query 不调用 provider.encode(query=True)。
- 证明 provider 加载失败、单条文本编码失败时普通检索继续可用。
- 证明 Core 关闭后后台线程可以退出。
- worker 不得与主线程并发操作 SQLite 连接；向量缓存更新必须有明确的线程安全策略。

## 4. 轻量集成验收

必须在临时真实 Companion SQLite schema 上测试，不只测试离线 Archive。

至少运行：
1. 现有 companion/tests/retrieval_test.py 全部回归。
2. 新增的 K / Token 双上限测试。
3. 新增的 BGE worker / cache / fallback 测试。
4. 现有 Core 与 Host 相关原生测试，确认 RETRIEVAL-029 自动注入、跨轮 Exposure、手动工具、Review 和 dialogue 捕获不受影响。
5. 如真实 BGE 文件可用，运行小规模真实模型 smoke test；否则只报告 fake provider 结果。

禁止调用在线主模型、Codex 订阅额度或任何付费 API。不要为了这轮测试建立大规模回答盲测；真实回答质量评估留到后续实际试用阶段。

## 5. 配置与日志要求

Host/Core 暴露以下配置，并在实现文档写明含义、默认值和单位：

- recallNodes：默认 3，保持现有含义。
- recallEvents：默认 3，保持现有含义。
- recallGraph：默认 3，保持现有含义。
- originalBudget：默认 0.25，保持现有 B25 定义。
- originalCandidateLimit：默认 32 条唯一 Event。
- originalTokenCap：默认 4096 Token，按本轮原话增量计量。

日志或诊断应能看懂地报告：
- Node/Event/DAG 实际返回数量；
- 原话候选去重前后数量、K 截断数量；
- 本轮原话候选总 Token、比例预算、硬上限、实际交付 Token 和剩余数量；
- TokenCounter 使用 o200k_base 还是 UTF-8 估算；
- BGE 状态、已完成数量、待处理数量和模型版本。

不得把数据库 ID、Event ID、Node ID、原话内容或其他私人记忆文本写入普通日志。

## 6. 交付物与完成标准

在 refactor-020-retrieval-bounds-bge 分支提交实现，并更新 companion/RETRIEVAL-IMPLEMENTATION.md，增加“原话数量/Token 双上限”和“BGE 后台预热”两节，包含：
- K 和 Token 硬上限的计算顺序与配置；
- B0、B100_K、B25/B50 的通俗定义；
- RETRIEVAL-028 冻结题集的候选条数和 Token 分布统计；
- BGE worker 生命周期、批量策略、缓存键和重启行为；
- BGE 是否在当前环境真实启用，若否，明确说明；
- 测试命令、通过结果、未解决问题。

更新 agent-handoff/RESULT.md，注明 Task ID、实现分支、基线 SHA、最终提交 SHA、测试结果、K/Token 默认值依据、BGE 实际测试状态和未解决事项。

**完成标准：**原话候选在 Event-first 合并去重后受 K 限制；原话交付增量同时受 B25/B50 比例和绝对 Token 上限限制；Node/DAG 正文不被这两个限制裁剪；BGE 历史向量由后台预热而非每轮用户请求逐批计算；预热期间 BM25 正常可用；轻量 Core + Host 回归通过。

只提交实现分支，不合并、不部署。完成后停止，等待 Chat 与主人审查。若真实 BGE 模型文件不可用，完成 fake provider 测试并如实报告，不得下载模型或扩大任务范围。
