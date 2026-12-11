# RESULT

Task ID: REFACTOR-007  
Status: COMPLETED  
Verdict: 流程与 REFACTOR-006 相容，实施前补齐四处契约

## 1. 总体判断

新增经历整理与历史回顾可以共用同一套原话、DAG、人格、画像和工具。两者的区别在于**是否承担一个事先固定的新增范围，以及是否有资格结算该范围**。允许相互转向、暂缓和零产出。潜在线索用普通索引表达足够，现阶段无需候选区、成熟度字段、第二个 Agent 或历史遍历进度。

| 优先级 | 具体失效情境 | 最小修订 |
| --- | --- | --- |
| 阻塞 · 片段保存需绑定读取视图 | 模型看了 A、C，以两个端点提交，B 恰好在读取后、写入前到达。此时即使保存瞬间冻结成员，历史依据也会多出模型未见的 B。 | 区间选择引用本次实际取得的稳定视图或确认的精确成员。保存按该视图冻结成员，遇截断、失效或权限变化时补读或报错。 |
| 阻塞 · 新增结算资格 | 一次定期机会里模型改为看历史、只看一半新增输入，或在排队中取消，最终无索引。若把这些情况都当“零产出完成”，未审视原话会被跳过。 | 仅对绑定了固定新增范围、材料已提供且显式确认该范围处理完毕的 run 结算；允许确认审视后零修改。历史探索、仅部分已读、暂缓、取消、失败均不推进该范围。 |
| 阻塞 · 原子应用和重试 | 任务边读边写，随后被取消；或当前对话先改了画像，后台按旧 revision 提交。若先写部分内容或先推进游标，重试时会出现重复索引、绑定失配或丢修订。 | 例行新增任务把变更先暂存或最后一次提交。用同笔 SQLite 事务校验任务、游标与基础版本，接着写变更和成功回执。前台即时提交保持独立。 |
| 阻塞 · DSH 执行身份 | 复用 004 同会话 followup 运行后台整理，排队就回报 submitted，其助手正文也可能进入原话库；独立模式目前禁止所有工具。 | 认清公开 followup、前台认知工具与内部 run。首期后台用独立 DSH run 和受控工具，以原生终局与 Core 回执收口。混合回合未验收前，同会话只做用户对话中的即时工具写。 |
| 重要 · 原话独立可发现 | 只从索引进图，或把当前 128 条近邻当历史搜索，较早且未建立索引的一组相关对话永远进不了回顾。 | 单独提供原话搜索、时间/会话浏览与邻近展开，空索引库也可用。无需先判断一条原话“是否已经被覆盖”。 |
| 重要 · 版本与权限 | 新反例覆盖旧认知后，旧画像修订引用当前索引正文。随后节点解除绑定，已打开会话若继续将旧入口当成现行承诺，就可能按过时内容行动。 | 冻结引用 revision 和证据成员。用途绑定与节点/关系变化原子校验，固定会话内容只作历史快照，实时行动以当前授权或已确认事实为准。 |
| 可延期 | 固定路线、探索历史持久化、按访问量推荐冷门区域、自动规律检测、进一步优化排序、后台在主会话抢压缩时机。 | 先用直接的历史日期/会话入口与原有检索，看到真实重复后再补轻量提示。 |

## 2. 对第 2–9 节逐项审查

### §2 消息单条保存，片段作为引用单位

三层可以清楚并存。**事件 ID** 固定一条原话；**片段选择**让 Agent 用起止位置或选定的窗口理解语境；**持久证据**是选择时已呈现的、有顺序的准确成员。模型只提交一个或多个选择标识及必要的可见端点，无须逐条挑 ID。端点要在同一个已授权视图中按源位置解析。跨会话用多个各自稳定的片段，允许重叠和单消息片段；邻近上下文可扩读，但需要明确纳入某次证据才进入修订历史。读取视图若分页、隐藏或截断，要能辨认不完整。已保存的引用继续报告不可读成员或缺口，不能换成后来补进区间的消息。是否属于同一自然讨论仍由 Agent 判断，Core 只保连续选择中的成员身份、排序、权限及可解析性。一个片段提供语境，其中的每句话不必分别证明每个观点。 [companion/adapter/dialogue.mts:38](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L38) · [companion/core/domains.py:84](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L84) · [service/batch_index.py:63](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/batch_index.py#L63) · [service/api/routes/read.py:8](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/api/routes/read.py#L8)

004 已提供记录用的来源时间、序号及批内位置，也有笔记引用原话的路径。当前 `Memory.record` 的重复比较只有会话、角色、文本和附件，需补齐不可变来源字段的检查。发生时间/源顺序用来呈现经历，摄取位点用来划例行工作边界。对部分载入的宿主消息或回放确认失败要先恢复，再推进原始捕获自己的确认位点；补入 Core 的早期原话在新的摄取位点进入审视。前一阶段用实际 DSH 日志确认原始捕获恢复边界，不能把 “有内存事件” 当作 Host 已持久化。 [companion/adapter/dialogue.mts:75](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L75) · [companion/core/domains.py:91](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L91) · [companion/core/domains.py:173](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L173)

### §3 建立与维护索引

现有规范能为模型避免碎片化提供指导，无法承诺从此不重复。建议明确“未来能否通过它解决一个独立回忆问题”作为取舍方法，并给两种例子。同一约定被重复提到，优先找旧入口并补另一段完整交流。尚未成熟但值得跟进的反复情境，可以建一个明确陈述不确定性的普通索引。对很短但可独立回查的信息，允许单消息来源。把“优先找已有”写成正常使用步骤，不要求每次即时写前穷尽历史。取消、暂缓或零产出都有效。并发运行中的**同操作重复**用幂等键防，**语义重复**留给检索、版本更新或后续合并。后端拒绝越权、版本冲突与无效图操作，无须打相似度阈值强制合并。旧版字面近似证据与可辨识标题的经验支持这条划分。 [service/evidence_match.py:32](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/evidence_match.py#L32) · [docs/current/l3-title-rules.md](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/docs/current/l3-title-rules.md)

### §4 新增经历与进度

- **分开两种进度。** 原始捕获位置是事件是否已持久记录，下游游标是固定新增输入是否完成审视。证据引用是“某次认识使用了哪些经历”，不参与进度计算。即时索引写入即使附完整证据，仍不代表邻近材料已审视；例行再次看到同一原话是正常的，优先读最新索引及 revision。
- **范围、载入和完成。** 一期按一个作用域内的持久摄取顺序选取可交付的连续前缀，封存起点、终点及精确成员或等效快照，同时保留稳定批次 ID。例行进度的保证是材料实际提供并显式确认完成，系统无法验证模型主观理解。分段太大就从开始选择更小批次，或按稳定范围分页后再确认。中途放弃整批、选择只看历史、只载入首页或输出截断，均保留游标。若需要较早跳过某段，可在看完该段后选择零修改，无需制造索引。失败后继续同一逻辑输入，晚于固定上界落库的早期对话进入下一批。
- **提交和重试。** 读工具给后台 run 完整上下文和当前 revisions。模型交最终变更计划或用工具暂存后，Core 对 scope、run 的结算资格、游标起点、证据、节点及绑定 revision 做校验，将变更、终态回执和游标合并成一次事务。零修改同样落成功回执。另一个 run 抢先写同范围或当前版本已变，要全笔冲突并重新读取，避免覆盖用户对话中刚写的内容。同一已提交尝试的重复完成回调返回原回执，内容不同须报冲突。未提交的失败尝试可重新准备计划，仍复用原逻辑范围。回执提交后丢 IPC 响应时先查回执；在提交前取消则丢弃该 run 的暂存。明确“已提交”是不可取消的边界，恢复不能把它标成未做。现有 Core 的 pending 笔记和执行回调在进程内，原有笔记实现也会硬性要求短笔记，不能直接当此协议。 [companion/core/domains.py:136](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L136) · [companion/core/domains.py:159](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L159) · [companion/core/main.py:53](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/main.py#L53) · [docs/current/l3-digest-quota-fail.md:63](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/docs/current/l3-digest-quota-fail.md#L63)

### §5 历史回顾

原话工具要支持直接搜索及按会话/时间浏览，进入较冷的时间段后还能找到原文、展开相邻消息，再选取片段。可返回权限范围、页边界和是否截断，搜索无命中时可浏览。即使一个索引都没有，这条路径也要有效。当前 `Memory.recall` 只在最近 128 条原话、32 条笔记中排序并返回最多四条裁剪结果，缺这个入口；可先用权限过滤的日期/会话列表和简单检索，留排序、分块给实现。无需把“未被索引捕获”变成布尔状态。同一原话即使已被另一种解释引用，仍可被重新发现。 [companion/core/domains.py:100](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L100) · [companion/core/domains.py:117](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L117)

避免回顾总从熟悉节点出发可先依靠使用规范，提醒换一个日期、会话、自然语言问题或查看原话。会话内可附最近一次入口，若试用仍持续重复，再保存少量近期的入口 ID 或范围和执行时间，丢弃或失败记录按需要取舍。它不标记节点优先级、不屏蔽再次访问，不需要全局日志或“覆盖了多少”的指标。

### §6 转向、提醒与执行来源

一次新增整理可以扩读早期经历并记录反例，历史回顾也可以转而读看最新原话。**查到什么不决定游标，Core 赋予的起始范围和显式结算才决定游标。** 后端从可信的会话/run 环境绑定写入权限与可结算范围。历史回顾工具或普通的写操作不能凭模型参数添一个游标。如果回顾途中确实要承担一个待处理范围，由 Core 另开或显式接管已有固定批次，仍按同一提交契约办理。后台主线切到历史后，若新增范围未审完，首版可整批暂缓。历史成果确需立即保存时可单独以普通写提交，界面和回执要让调用者知道它不属于被取消的例行提交。

统一提醒只给机会与入口。可提示“有一个新增范围”及“可以看历史”，无需每次都做两种。已经承担固定范围的 run 则需区分“看过且零修改”和“本次没审完”。模型自行决定观察深度、是否查更多、有无输出。Adapter 负责把 run、原生会话、实际回合及取消联系起来，Core 负责审视范围、写入和终态。读取历史本身也不会倒退游标。 [companion/adapter/index.mts:86](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L86) · [companion/adapter/index.mts:94](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L94) · [companion/core/main.py:53](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/main.py#L53)

### §7 长期规律与矛盾证据

潜在线索用普通索引和自然语言即可。建议给 Agent 一条可执行指引：写清可检索的主体、发生情境或时期、已经观察到什么、仍不确定什么，以及哪类反例有用。检索支持自然语言索引和原话直查，再用来源范围扩读。表示方法允许一边积累新观察，一边改写旧理解；也允许长期保留原表述及独立访问价值。行为判断可依据时间变化、情境差异、旧解释错误或不足以判断等原因，Core 既不自动推断，也不要求模型每次标出固定类别。测试用同一主体在不同时间与场景的合成反例，分别检查“补情境”“纠正”“仍存疑”能表达，避免用固定次数或跨度验收。

工程最低保证是修订前后的正文、base revision、必要的原话片段与引用的旧节点 revision 可追溯，旧版本可正常指回原来所见。将来原话丧失授权或失效时，给出引用不可读原因。自然语言理由和原话来源可分开，主动作出的价值选择允许没有对话证据。明确拒绝以相似文本唯一推定事实，旧版 `as_of` 会隐藏截止后修订的记录，无法还原当时版本。 [service/api/routes/read.py:8](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/api/routes/read.py#L8) · [service/evidence_match.py:32](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/evidence_match.py#L32) · [companion/core/domains.py:28](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L28)

### §8 人格、画像、持续绑定

沿用 006 的受保护角色绑定、普通节点与特殊用途的权限区别。两种活动都可以提出修订，但通过同一个 Core 校验入口授权，采用同样的 base revision、理由、片段与旧节点 revision 契约。普通 DAG 写入不能绕过身份保护。若一组操作要把新认知写进画像、同时改/解绑定，就把图、角色和绑定合为一次逻辑变更再提交，例行整理还须和范围的成功回执同一事务。删除或拆并有绑定的节点时，调用方显式选择保留、迁移或解除，既有证据定位不变。

会话初始化按 006 固定角色版本与绑定清单快照。建议一次读到一致版本的角色正文和绑定关联节点描述，避免并发提交时混搭；当前主会话靠工具结果和按需读取看到修订，新会话读最新的一致快照。已有会话若仍看到旧的已解除提醒，该文本是旧快照的回忆入口。实际履约前按当前状态确认相关范围，单方观察或愿望不产生行动授权。要不要让原会话显式切换人格版本、某项约定服务于提醒还是可行动的约束，仍是产品决定。 [companion/adapter/index.mts:60](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L60) · [companion/adapter/index.mts:128](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L128) · [service/tasks/relationship.py:63](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/tasks/relationship.py#L63) · [panel_readers.py:704](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/panel_readers.py#L704)

### §9 提醒、排队、取消及恢复的 DSH 映射

| 方式 | 真实宿主/骨架证据 | 007 的最小要求 |
| --- | --- | --- |
| 正常用户回合中的即时整理 | 原生回合可以执行工具。004 在真实用户回合完成后向 Core 报告，现有 IPC 只转发工具名和模型参数。 [companion/adapter/index.mts:86](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L86) · [companion/adapter/index.mts:118](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L118) | Adapter 传可信会话、用途和调用身份。Core 写入回执明确告诉模型变更已提交。只修订所涉状态。用户随后取消无法反转已完成提交，亦不结算例行范围。 |
| 同会话 followup 或无唤醒提示 | 原生 `followup()` 入 next-turn 队列并唤醒，`inject()` 只排到 next-step；取消可清 inbox。004 followup 立即回 submitted，且对登记的公开 followup 可保存助手回复。 [packages/core/agent-loop/src/agent.ts:163](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L163) · [companion/adapter/index.mts:104](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L104) · [companion/adapter/dialogue.mts:62](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L62) · [companion/tests/verify-native.mjs:173](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs#L173) | 公开 followup 不能作为内部任务完成依据。被动提示也要标专用来源并验证合成输入不误录，queued 和读到提示均不是审视回执。若需在主会话后台运行，先验证并发用户到来时如何绑定结果、取消和阻止误投递，验证前保留即时工具路径即可。 |
| 独立内部执行 | 004 `runInternal` 创建独立会话、等 idle 并查 completed turn，再回传输出；当前 guard 禁全部工具。公开 DSH 有 agent 作用域 `tools.restrict` 和调用端 `guard`，scope 注册的工具仍可见。 [companion/adapter/index.mts:48](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L48) · [companion/adapter/index.mts:151](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L151) · [packages/core/tools/src/index.ts:1099](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1099) · [packages/core/tools/src/index.ts:1136](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1136) | 白名单授予原话、索引读取，以及受控暂存或提交能力。Core 以可信 run、scope 校验操作，宿主执行终局和业务的足量材料、完成确认、原子回执都须成立。取消/超时/崩溃后按回执恢复，不从一般的 `turn/end` 推定成功。再用真实 Host 验证输入和输出不会混进正常对话或送到外部。 |
| 压缩、轮换与恢复 | DSH 基线的 compaction-basic 在 pre-step 和 request-error 处理压力及溢出。现有夹具验证了重启后新会话，尚不能证明恢复旧会话的一次性初始化。 [packages/compaction/compaction-basic/src/index.ts:158](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/compaction/compaction-basic/src/index.ts#L158) · [packages/compaction/compaction-basic/src/index.ts:190](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/compaction/compaction-basic/src/index.ts#L190) · [companion/tests/verify-native.mjs:183](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs#L183) | 压缩时机是可用的机会时再接，先不依赖一个尚未验证的稳定“压缩前整理”钩子。初始化快照、捕获对账和例行回执分别恢复。真实用户抢占或恢复时，仍只能结算固定范围内确实完成的批次。 |

旧版补跑用执行时间推进逻辑窗口，可能跳过迟到材料。旧内部交接也曾经被 QQ watcher 当普通回复转发。007 的规则应明确保证下次有机会审视和不外发，这两件事都不依赖模型遵守 prompt。 [docs/current/l3-digest-quota-fail.md:63](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/docs/current/l3-digest-quota-fail.md#L63) · [docs/current/handoff-leak-to-qq.md:29](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/docs/current/handoff-leak-to-qq.md#L29)

## 3. 建议写回 006 的精确文字

以下是后续整合稿的替换段落，原任务文件不作改写。

**006 §2 替换“单条消息是基本存储单元”所在条目**

> 单条有效消息是原始存储单元。Agent 通过一次授权读取中的起止位置，选择自然对话片段。片段通常保留澄清、解释、提问与回应所需的连续语境，独立单条也可成段。一个索引可以选择一个或多个片段，包括来自不同会话的片段。提交应沿用已读取的视图，冻结各片段有序成员，区分证据与仅为理解扩读的上下文。迟到、重新排序或索引变动不得改变既有证据成员。

**006 §4 在检索与维护段之间加入**

> 新增经历整理从固定的新增原话范围开始；已有记忆回顾可以从普通线索、长期认识、某个时间段、会话或直接原话开始。两者可互相转向，共用原话、索引和写入工具。回顾没有全局游标，且能直接发现未被索引吸收的经历。潜在规律、反例和不确定性可写成普通索引，随证据修订；不设自动晋升或固定证据阈值。索引以独立的未来访问价值取舍，通常先查已有入口，同时允许记录弱但值得回查的信号和暂缓。

**006 §7 替换最后一条进度说明，并补到“定期提醒”条目之后**

> 定期提醒可提供新增审视与历史回顾两类入口。主会话即时写入可独立提交。只有 Core 已绑定固定权限范围、输入成员及起止位置的新增整理 run，在相关材料已提供且明确完成审视后，才能为该范围推进游标。成功允许零修改。开放回顾、即时写入、仅提交到宿主队列、范围未审完、取消或失败均不得推进。游标使用持久摄取顺序，迟到经历进入后续范围。修改、成功回执与游标在同一事务中提交，同一已提交任务的重试返回原回执；失败可在同一固定范围开启新尝试。

**006 §7 在执行边界后补一句**

> 公开 followup、正常交流中的工具写入与内部认知 run 使用各自的执行来源与结果语义。后台执行须以可信 run 身份、权限、原生终局及 Core 回执收口。持续绑定与人格/画像变更使用当前版本校验，新会话读取一致的新快照，旧快照与实时行动授权分开。

## 4. 最小纵向验证切片

做一条切片即可检验新增与历史互通，保持同一套原话和写入工具。先用合成 SQLite 与 Core 验证契约，再在 004 隔离 Host 夹具上验证执行边界。最后用少量真实模型任务判断使用规范能否抑制碎片化同时保留弱信号。

| 用例 | 验收条件 | 证据层 |
| --- | --- | --- |
| 原话先于索引 | 用空索引库跨时段搜索，找到一段早期交流，读完整前后语境，保存一个自然片段。读取、提交之间补入一个源顺序居中的原话，旧片段仍解析原先的成员，新原话进入后续摄取批次。权限/分页遮住中间材料时可诊断并补读。 | Core 合成；摄取与 replay 另测 Host |
| 一份经历两次审视 | 主会话即时建一条普通线索，例行批次仍覆盖此前原话，并能发现现有线索、补证或零修改。开放回顾读到新增原话但不改例行游标。 | Core 合成；不重复索引由模型行为评估 |
| 生命周期、竞争和重放 | 固定批次只展示部分、先发后取消或模型失败均不推进；完整审视且零修改推进。提交前另一会话先改同节点或同范围，整笔冲突且可重读。提交后丢回调、重复提交、重启都查到原回执，只有一笔状态变化。 | Core 原子性与持久恢复；真实 Host 查已到达/已结算的分界 |
| 历史回顾反例到长期状态 | 从较早且无索引的原话发现反例，扩读完整片段后修订普通索引或画像，保留旧理解及原因。并发改绑时取得一致结果。新会话看到新 revision 和有效绑定，已打开会话仍可回查当时版本。 | Core 加 Host 初始化恢复；是否充分解释情境由模型行为评估 |
| 内部工具与用户插入 | 独立 run 可查指定范围，越权工具与原话访问被拒绝。对用户并发输入、取消、重开/压缩做合成回合测试。只把符合契约的完成交 Core；普通对话库和外部输出中没有内部提示或结果。 | 真实 DSH Host；再单独验 GUI 可见性 |

## 5. 决策归属

- **已敲定的流程语义**：完整保存有效原话，选完整自然片段并稳定引用。新增范围显式结算，历史回顾开放探索。两者共享工具和数据，均可即时发生或零产出。人格/画像和持续绑定按原有权限演化。Core 保证引用、隔离、冲突、提交和恢复；Adapter 保证来源、宿主事件关联和对外边界。
- **交给 Agent 的判断**：片段语义边界、独立的未来访问价值、先复用还是开新节点、是否保留不确定观察、反例表示推翻还是情境差异、是否继续探索、是否修订长期状态。轻量探索提示与实例能帮助选择，不用后端强制。
- **仍需主人决定**：默认允许后台独立审阅哪些具有明确边界的资料；前台与后台对受保护角色和持续事项的自主写权限是否完全相同；哪些约定只用于记录与提醒，哪些会影响行动；会话保留历史快照时，是否提供用户可主动切换至当前版本的入口。每批材料上限、探索记录是否需要持久、检索参数和内部工具粒度可留给实作与试用。

## 6. 核对范围与已验证证据

- **版本。** 当前远程 `main` 与本机旧 HEAD 均为 `5c03739776a9452540a8c60876b880abfd0cb6db`。远程新骨架是 `a48c595c8d9eaba99c01aec799b0c736103f6f5c`，本机审阅副本 HEAD 为 `d4b879dc4f00bc320c441c950845d82a7dd4d2ab`，文件树为 004/005 已核对过的同一 `2e1a6859514dc837e712f0c8f40078d87afa2592`。存储沿用当前 Python SQLite。核对原生包锁定 `dsh-v0.2.1-rc.3` 的公开提交 `1f81c047fc48fa190a683e469daa699857e9afe8`。 [companion/core/store.py:21](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/store.py#L21) · [006 方案](https://github.com/meijn572/dsh-qqbot/blob/d3a0aee4674530b7e4b29dc265824c1cc5fde8bb/agent-handoff/TASK.md) · [006 审查](https://github.com/meijn572/dsh-qqbot/blob/62bc23084599361032dba9b8697aa01a19a4e0f9/agent-handoff/RESULT.md) · [005 历史](https://github.com/meijn572/dsh-qqbot/blob/e157e1171ac898ec5ca424bfccf72a57817f24fc/agent-handoff/RESULT.md)
- **源码已证实。** 单条来源坐标、当前判重字段、近期检索上限、同会话 followup 回报 submitted、独立工具 guard 与原生 no-wake inject 行为，见上文精确锚点。006 合成复验的同会话公开输出入库及同 ID 来源坐标变化默许，适用于此固定骨架。
- **本轮合成验证。** Python sqlite3 内存表中，端点区间在新消息晚到后扩张，以已读视图封存的集合维持原成员，晚到事件可进入下一摄取批次。事务对照确认历史回顾和只读部分批次均不推进、旧 revision 使整个提交回滚、零修改可成功、重复回执不二次应用、不同任务的陈旧范围被拒绝。这是对契约的最小演示，尚无 007 产品实现、真实并发或故障注入验收。
- **待验。** 真实 DSH Host 的后台工具白名单、并发用户与定期执行的归属、暂停/恢复与输入实际呈现边界、压缩或重开如何保持初始化快照仍需隔离验收。实机 GUI、真实模型回顾是否主动换路径、能否在不制造重复的情况下保留弱信号，本轮没有测试。

---

## REFACTOR-008 · Phase 0 实施计划

Task ID: REFACTOR-008  
Status: PHASE 0 COMPLETE · AWAITING CONFIRMATION

### 1. 核验基线与实施起点

**建议批准 Phase 1 的范围是原话 → 冻结片段 → 一个可找回的索引 → 一次有证据的画像修订 → 新会话读到新版本。** 这条切片同时验证数据、模型工具和原生会话入口，足以暴露会跨阶段返工的边界。后续阶段只在各自确认后实施。

| 项目 | 本轮核验 |
| --- | --- |
| 远程新骨架 | `companion-control-desktop` 当前 HEAD 为 `a48c595c8d9eaba99c01aec799b0c736103f6f5c`，仍等于审查基线。 |
| 本地副本 | 当前分支为 `companion-control-desktop`，工作树干净，本地 HEAD `d4b879dc4f00bc320c441c950845d82a7dd4d2ab`；文件树 `2e1a6859514dc837e712f0c8f40078d87afa2592`，与此前对这一个远程 SHA 核对的树相同。实施时用远程审定提交作为父提交，避免把本地不同历史当作远程 HEAD。 |
| 旧基线 | 远程 `main` 和本机旧 HEAD 同为 `5c03739776a9452540a8c60876b880abfd0cb6db`。 |
| 宿主 | 直接从本机安装包的 `app.asar` 读包清单。Desktop、Desktop runtime、agent、tools、session、system-prompt 和 compaction-basic 都是 `0.2.1-rc.3`。公开标签 `dsh-v0.2.1-rc.3` 解析到 `1f81c047fc48fa190a683e469daa699857e9afe8`。本机 Node `22.14.0`。 |
| SQLite | 实际 Python `3.14.5`，标准库 SQLite `3.50.4`。`store.py` 使用 `application_id`、`user_version=2`，含 v1→v2 原话来源数据迁移。当前表 `personality`、`dialogue`、`recall_note`，无目标 DAG、引用视图、角色修订历史或整理回执。 [companion/core/store.py:8](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/store.py#L8) |
| 历史 | 006 的 TASK / RESULT 及 007 的 TASK / RESULT 与任务指定的是同一版本。005 关于批号漂移、历史可见性及内部回复误投递的教训由上一轮验证传入。本轮读取固定源码、包清单和版本；测试入口已核对，未重跑数据库测试或启动 Host。 [006 审查](https://github.com/meijn572/dsh-qqbot/blob/62bc23084599361032dba9b8697aa01a19a4e0f9/agent-handoff/RESULT.md) · [007 审查](https://github.com/meijn572/dsh-qqbot/blob/1d983ed263378cf2b8978e6aab0df8a4a5819532/agent-handoff/RESULT.md) |

### 2. 006/007 对应的实际改动接缝

| 目标契约 | 当前代码与已验证的边界 | 实施接缝 |
| --- | --- | --- |
| 原话来源、稳定 ID、取消、可重放 | `observeDialogue` 从 inbox spliced 取真实 RPC 用户，完成回合且 flush 成功才写助手文本。当前 `userIdentity` 的 RPC ID 标记来源，不验证身份。 `Memory.record` 的重复比较漏掉源时间、序号和序号内位置。006 已用合成数据实证这一点。 [companion/adapter/dialogue.mts:15](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L15) · [companion/adapter/dialogue.mts:75](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L75) · [companion/core/domains.py:58](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L58) | 照旧保留原话独立，补可信主人域、明确允许的事件来源、原生持久日志补扫、已确认摄取位点与原始坐标冲突。 |
| 原话独立检索与初始召回 | `Memory.recall` 只对 128 条近期对话、32 条笔记排名，最多返四条截断文本，缺分页和完整原话入口。Adapter 以每步输入触发查找并沿用 Session 缓存。 [companion/core/domains.py:117](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L117) · [companion/adapter/index.mts:61](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L61) | 用按目标类型的搜索/读取替代模型侧旧 recall。初始只给相关索引，原话搜索覆盖整个授权域并支持时间、会话、游标。不把 `recent` 当回退检索器。 |
| 片段/DAG/角色证据版本 | `note_evidence` 是按笔记查 ID 的先例；`Personality.update` 覆盖正文、递增 revision，旧正文和证据无历史。 [companion/core/domains.py:19](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L19) · [companion/core/domains.py:136](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L136) · [companion/core/domains.py:173](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L173) | 复用事件引用思路，采用已读视图和冻结成员。普通索引与角色共用节点历史，现有直接覆盖入口迁入受保护修订。 |
| 工具、会话快照与初始数据 | `Core.tool_invoked` 接模型参数，`Tool` 描述只有必填字符串；Adapter 注册后把工具参数直接送 Core。全局变量 `persona` 在工具回执后刷新，无法给每会话固定一版。 [companion/core/main.py:45](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/main.py#L45) · [companion/core/execution.py:23](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/execution.py#L23) · [companion/adapter/index.mts:118](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L118) | 受信调用者和类型化参数分离，使用受保护用途入口；按逻辑会话读取并保存初始化版本，工具回执告知当前修订。 |
| 例行进度与内部运行 | `RecallReview.prepare` 选近期材料并要求短笔记；in-flight 状态在内存。公开 followup 回 submitted 且公开助手可以入库；`runInternal` 有独立原生会话、完成检查及全工具 guard。 [companion/core/review.py:31](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/review.py#L31) · [companion/core/main.py:53](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/main.py#L53) · [companion/adapter/index.mts:48](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L48) · [companion/adapter/index.mts:94](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L94) · [companion/adapter/index.mts:151](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L151) | 新审阅 run 以稳定输入和终态回执取代自动短笔记。先用 Core 对账契约，后接能证明隔离的 DSH 调度和白名单。 |
| 已有验证入口 | `core_test.py` 通过子进程消息测试记录、来源、迁移和笔记；`verify-native.mjs` 通过隔离 Web Host 和官方包 Desktop Host，`native-fixture.mts` 作模型夹具；目前主要用完成、取消和新建会话验证。 [companion/tests/core_test.py:46](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/core_test.py#L46) · [companion/tests/verify-native.mjs:121](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs#L121) · [companion/tests/verify-native.mjs:227](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs#L227) | 在这些入口扩充阶段验收，并更新旧工具/笔记断言为新契约。桌面窗口、旧会话 resume/fork、压缩与隔离另验。 |

### 3. 最小 SQLite 模型和接口

以下表名和方法名是计划中的本地名称。数据库仍由 Python Core 单独持有。每阶段对新加的约束、DDL 和 `user_version` 同一迁移提交；拒绝未识别的文件头或 schema。阶段验证和回滚用独立测试目录，两套二进制/文件分别指向兼容库。优先新建 **v3** 目标测试库；只有需要覆盖现有骨架 fixture 兼容时，才在明确的隔离 v2 副本做 v2→v3 前向测试，旧角色正文可作为无历史证据的初始版本、旧坐标缺失保留空值，`recall_note` 留作旧测试输入及必要的可追溯记录，不批量转 DAG。新库保留明确数据版本。应用回退使用旧代码及迁移前的隔离副本，保留失败快照，不在 v3 上直接运行旧程序。后续没有表变化的阶段不用为凑版本升号。

| 数据 | 最小契约 |
| --- | --- |
| `dialogue`、摄取确认 | 复用原话表，确定单调的**已提交摄取位点**以及 Host 原始会话、事件 ID、源时间/序号/位置、角色、全文与附件引用。对已确认相同 ID，所有不可变内容按规范化结构比较，不一致即拒。源时间用于展示及过滤，摄取序用于固定新增输入。源侧补扫不把继承前缀当新消息，不能只按发生时间补。 |
| `node`、`node_revision`、`edge` | 稳定 ID、owner 域、当前 revision，版本保存正文、理由、来源和相关节点 revision。软删除可保留定位。边是同域两个稳定节点 ID、唯一对；写事务检查最终图无环。范围遍历以节点去重、结果有界；图修订后的旧游标明确失效。 |
| `evidence_member`、已读视图凭据 | 按节点 revision、片段、序号保存冻结有序事件 ID；一个 revision 可有多个片段且允许重叠。工具读取返回绑定调用上下文的不透明视图句柄和可见位置；写入据此选择有序范围。仅有头尾游标、分页占位或截断标记时，先补读再存。首版视图可进程内限期保存并校验，重启后失效并要求重读。历史引用持久且不依赖凭据寿命。 |
| 角色用途、Session 初始化快照 | 角色绑定按主人域和角色唯一，指向受保护的稳定 ID；保存用户初始人格与可选初始画像。计划对未提供画像建立空正文，供主体后续形成，调和 §1.6 与 §6.1 的文字。快照按逻辑会话固定一组 role revisions 和对应渲染/引用，原会话靠工具读新修订；新会话原子取当前版本。Phase 5 扩加绑定成员版本。 |
| `pin_binding`、`review_batch` / 回执 | Phase 2 增最小持续绑定持久化和结构更新契约；Phase 3 增例行游标、固定范围、逻辑批次与执行尝试身份、完成回执。日志可保留诊断，但不作为全局探索或记忆评分。 |
| IPC 与模型工具 | 保留现有子进程 UTF-8 JSON-lines。Core 描述有限的类型化参数；Adapter 启动握手同时升级两端，若握手/返回字段不兼容才升协议号并同步测试。接口可收敛为 `memory.search(target, filters, cursor)`、`memory.read(target, ref, view)`、`memory.apply(changes, expected)` 和独立受保护的 `role.revise/rollback`。IPC 调用身份在宿主信封内，模型只提供业务参数。 [companion/adapter/core-process.mts:30](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/core-process.mts#L30) · [companion/core/main.py:87](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/main.py#L87) |

读取设计把**搜索摘要**和**原话读取**分开。首版可用参数化 SQLite 全域/筛选词项检索、稳定分页与读完整原话；FTS 或向量只有在性能/语言效果验证后选用。原话排序用会话源顺序和可区分的事件 ID，跨会话浏览用时间与稳定分页键。选择句柄绑定实际已返回、可用于引用的原话范围。用于排序的摘要、工具超预算未发出的内容都不能生成有效凭据。

### 4. 分阶段实施文件、验收和回滚

未来从固定远程提交创建隔离实现工作树，阶段提交保留父提交和测试结果。以下命令均在该工作树的 `companion` 目录执行，并使用隔离测试库。各阶段沿用既有测试入口，测试用例名按落地代码记录。

```powershell
# Core 回归
python -B tests/core_test.py -v

# 隔离 DSH Web Host + 安装包内 Desktop Host
$env:COMPANION_TEST_DSH = 'D:/ds_harness'
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node tests/verify-native.mjs
```

#### Phase 1 · 最小纵向认知闭环

| 顺序 | 修改文件 | 交付 |
| --- | --- | --- |
| 1 | `core/store.py`、`core/domains.py` | 建 v3、原话严格幂等、单调摄取位点、按时间/会话和授权域分页读写。实现可用视图和冻结选择。Core 记录已摄取 ack；先保留原有事件读取逻辑，再做存储补扫对账。 |
| 2 | 新 `core/cognition.py`、`core/main.py`，必要时 `core/execution.py` | 在同一 Core 中加普通索引 CRUD 的最小子集、加边和有界导航、revision、角色保护、证据提交及 rollback。人格和画像使用同一版本接口，普通图操作不能改角色绑定；按当前基线移除直接覆盖工具。 |
| 3 | `adapter/dialogue.mts`、`adapter/index.mts`，必要时 `adapter/core-process.mts` | 接可信 owner 和会话/执行信封，实现宿主日志补扫与完成助手写入、按真实新输入触发索引召回、受控工具 schema、固定会话初始化读取。当前会话中通过工具取得新 revision，新会话读一致快照。 |
| 4 | `core/review.py`、`tests/core_test.py`、`tests/native-fixture.mts`、`tests/verify-native.mjs`、`tests/inspect_db.py`、`README.md` | 目标模式停止成功回合自动写短笔记，将旧自动笔记挂为静态测试模块或复用已有额外模块验证通用执行契约，避免旧 notes 成为新索引回退。查库脚本改用新表，夹具改为搜索、片段、修订和快照闭环。 |

**关键实现边界。** `Memory.recall` 的最近窗口、四条截断以及在原话/笔记混排的做法退出目标产品路径。自动召回仍可限制当前回合预算，但只给真实用户新输入触发，允许零条。模型继续走独立原话搜索和分页。用 Core 生成的按会话/请求凭据把实际读出的片段和修改绑定；首版所有正式证据都从显式读工具获得，避免猜测当前模型已看到哪些消息。原话补扫优先验证同一逻辑 Session 重放、确认丢失、回合取消与宿主 flush。对 fork 先排除继承事件，依赖原始命名空间和宿主能辨认继承边界；Phase 5 补全 fork/恢复实测。角色快照使用按会话注册或由会话取固定内容的 System section，实际入模后的版本以 Host 测试为准。

**门槛、测试、回滚。** 执行 Core 与 Host 两条命令。Core 增加超过旧 128 条窗口的旧原话、无索引搜索、分页、同 ID 来源冲突、迟到片段多成员、双路径去重、环拒绝、角色保护、并发旧版本和回滚。Host 夹具做一次真实 RPC 来源对话、两次工具读取、一次带证据的画像修订，核对旧会话和新会话的实际模型输入、原话写入及合成内容过滤。Core 测试不能替这一项。若不满足来源持久性或固定快照验收，保留阶段失败快照，回到 004 提交和隔离 v2 基线；下一阶段等待，补扫失败在夹具内诊断。

#### Phase 2 · DAG 自主探索与完整维护

- **文件与顺序。** `core/store.py` 加绑定清单最小数据结构及交易所需约束，`core/cognition.py` 实现任意深度范围查询、反向导航、分页、明确的合并/拆分/软删除/重连，`core/main.py` 暴露结构化交易及冲突原因，`adapter/index.mts` 映射成熟工具规格。扩充 `tests/core_test.py`、`tests/native-fixture.mts`、`tests/verify-native.mjs`、`tests/inspect_db.py`。绑定持久化和变更校验在此阶段齐备，启动注入和自动提醒留到 Phase 5，Phase 2 因而能真实测试绑定迁移。
- **接口与依赖。** Phase 1 的 revision/证据可信边界先通过。结构交易要求每个受影响节点/绑定的期望版本和显式去向。检查最终图无环、作用域和受保护角色后，同一写事务处理边、引用和清单。对历史引用保留原 revision，替代入口由模型/用户明确选择。分页以稳定顺序和图 revision 识别过期；遍历有上限且返回明确续读或耗尽预算信号。
- **门槛、测试、回滚。** Core 与 Host 命令均跑。新增多父多根、深范围、重复路径、隔离、受保护角色、合并拆分、绑定迁移及事务 rollback。夹具验证模型工具能读取预期冲突/续页反馈。真实模型按一段复述、一段新事实和一段弱信号评估三个可接受决策，记录实际输出。复杂变更未通过时保留 Phase 1 的创建、修订和查询入口；数据库用变更前阶段副本。

#### Phase 3 · 固定批次与可恢复进度

- **文件与顺序。** `core/store.py` 增批次游标、逻辑批次、执行尝试和终态回执；`core/review.py` 将 `RecallReview` 的固定短笔记替成显式批次准备、提交与恢复；`core/cognition.py` 提供同一事务中的 staged changes 应用，避免嵌套独立提交；`core/main.py`、`core/execution.py` 挂固定范围、可信 run 上下文和完成回执。优先用 `tests/core_test.py` 与 `tests/extra_core.py` 的合成调用测试两次尝试、崩溃和掉回执。必要时扩 `tests/verify-native.mjs` 核对 IPC 类型。
- **接口与依赖。** 使用 Phase 1 摄取位点及 Phase 2 原子写，不以源时间为窗口。 `prepare` 冻结有界输入清单，上一次已确认位点是 CAS 前提；只有材料实际提供且显式结算、宿主终局成功、revision 通过，才在同一 SQLite 事务提交变更、成功回执和游标。无修改的成功也落账。已提交的重复尝试回原回执；不同负载或陈旧范围报冲突；未提交失败在固定逻辑范围重新准备。首版手工、可控触发或测试时钟验证**提醒候选**，生产式调度放在 Phase 5 的宿主验收后。
- **门槛、测试、回滚。** Core 命令覆盖零产出、部分提供、历史回顾、即时写、取消和失败、晚到、并发修订、丢结果、重启重放；确认未完成的固定范围仍可重试。Host 命令做既有行为回归，结果不代表后台工具许可已验收。出现回执/游标问题时关闭批次触发，保留前台功能与诊断，隔离恢复至 Phase 2 数据快照。

#### Phase 4 · 开放回顾与长期认知

- **文件与顺序。** `core/cognition.py` 在既有 search/read/apply 工具描述提供完整片段、来源/反例和“可以不改”的指引；只有原话窗口、日期浏览或 revision 回查在试用中缺少才扩既有 query。 `core/review.py` 明确开放回顾没有待结算范围。 `README.md` 记录小型真实模型用例，`tests/core_test.py` 验证只走已有原话/图/修订接口和游标隔离，`tests/native-fixture.mts` / `tests/verify-native.mjs` 做工具连续调用回归。近期入口先在会话内附已有入口，实际反复打转才考虑最小持久记录。
- **门槛、测试、回滚。** 运行 Core 与 Host 命令。经阶段批准后用隔离的真实模型测试支持、反例、时变、情境差异和零产出，报告是否回查足量证据、避免凭空晋升、历史回顾是否保持新增游标。Phase 5 以前可用正常主会话手工触发，且无需配置未经授权的后台模型。模型行为不理想时回退指引或继续试验该查询，保留已验证的搜索和安全写入，无强制 schema 改动。

#### Phase 5 · 持续事件、统一提醒、内部执行

- **文件与顺序。** `core/cognition.py`、`core/store.py` 在 Phase 2 清单上加新会话快照内的绑定 revision；`core/review.py`、适量调整 `core/activity.py`、`core/main.py` 组合提醒入口和独立执行完成接口；`core/execution.py` 携带用途及受限能力。 `adapter/index.mts` 明确私有执行 scope、工具白名单及拒绝、当前执行来源、完成/超时/取消/恢复；`adapter/dialogue.mts` 给合成来源、私有运行和继承历史明确排除/对账。视试验选择 `inject` 或等效的一次性原生上下文载体。只有测试环境需要参数时才改 `scripts/host.mjs`、`scripts/prepare-desktop.mjs`。扩 `tests/verify-native.mjs`、`tests/native-fixture.mts`、`tests/inspect_db.py`、`README.md`。
- **门槛、测试、回滚。** Core 与 Host 命令通过，外加下节所列隔离桌面验收。注入仅为有效绑定的定位和描述。工具清单、调用端 fail-closed、回执归属、输入/输出隔离、取消与恢复都需要核对真实 Host。若隔离无法证明，保持自动后台关闭，继续使用已验证的前台写入和 Core 手工能力；内置公开 followup 不参与回退。失败快照与阶段前库分开保留。

### 5. 权限与行动授权落点

1. **可信主体在 Adapter 入场。** `adapter/index.mts` 只给已选定、受信的本机 Desktop profile 的普通用户会话建立 owner 域绑定。测试 profile 使用显式合成 owner，接入口与 Core 进程归属固定。`dialogue.mts` 检查普通用户来源及原生会话标识；`rpcId` 只用于入场去重和事件关联。当前骨架配置的 `subject` 只能分区，不能从模型参数升级进会话。Host 若无法证明该接入口确属选定的主人，本期该会话不给主人域数据；不为此实现多用户系统。已有隔离 Host 夹具有 cookie 鉴权，可扩展成可信入场和未知来源的成对测试。 [companion/adapter/dialogue.mts:15](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L15) · [companion/tests/verify-native.mjs:62](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs#L62)
2. **读写在 Core 统一授权。** `core/main.py` 验证可信调用信封和工具类型，`core/domains.py` 限制 raw 搜索、读取、扩展、分页及视图归属，`core/cognition.py` 校验索引、边、引用、快照和角色权限；`core/review.py` 校验批次与 run 资格。权限判断对直接读取 ID、遍历和重放同样生效。进程通信只在 Adapter 与其子进程之间使用，模型返回的 owner、作用域或工具许可不可信。
3. **运行与外部副作用在宿主受控。** `adapter/index.mts` 的内部 agent scope 以原生 `tools.restrict` 配合调用端 `guard`，按可信 run 许可只放记忆相关能力，拒绝其余或无法归属的调用。原生 scoped 注册仍可能在 restrict 下可见，验收必须覆盖实际调用与嵌套调用，不能只看模型清单。前台原生外部工具继续使用宿主既有作用域及具体授权，Core 的人格、画像、普通记忆和持续绑定没有授予权限的接口。双方确认可改变记忆或提醒，外部动作仍需适配系统上的范围匹配授权。夹具以无副作用的测试工具证明拒绝，不使用真实 QQ、发布、购买或外部账户。 [packages/core/tools/src/index.ts:1099](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1099) · [packages/core/tools/src/index.ts:1136](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1136)

### 6. DSH Host、窗口与模型验收

| 证据层 | 最小验证与记录 |
| --- | --- |
| 本轮已读源码与历史验证 | 006 已做 Core 五项回归及公开 followup 入库/坐标冲突两个合成探针，007 用 SQLite 内存表演示冻结成员及事务回执。004 已有 Web Host 和 Desktop Host 夹具结果。当前固定源码有原生日志 `snapshotEvents`、`flush` 和 `fork`，`inject` 可排队但不唤醒，`compaction-basic` 当前通过 pre-step/request-error 工作。它们是实现依据，不能证明目标初始化、隔离或恢复已经接通。 [packages/core/session/src/index.ts:725](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L725) · [packages/core/session/src/index.ts:1319](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L1319) · [packages/core/session/src/index.ts:1380](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L1380) · [packages/core/agent-loop/src/agent.ts:163](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L163) · [packages/compaction/compaction-basic/src/index.ts:158](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/compaction/compaction-basic/src/index.ts#L158) · [companion/README.md:31](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/README.md#L31) |
| Phase 1 隔离 Host | 对照原生事件日志、模型请求和 sqlite 行，核对原话完整、源元数据、去重、迟到补扫、真实用户取消后的保存、工具片段及有限预算、前台旧会话与新会话各一份固定快照。将规划中身份映射是否成立单独记录；使用相同词但来源不同的合成输入做负测。 |
| Phase 5 隔离 Host | 记录 queued、原生 admitted、terminated 和 Core 提交的相关 ID。验证 enqueue 后清队列、并发真实用户、内部 attempt 失败、终局已提交但 IPC 丢回执、重启 resume、fork 继承边界、压缩前后快照与一次性提示、解除绑定后新会话状态、白名单和实际调用拒绝。验证正常对话、输出通路和原话库均未出现内部内容。没有可证实的稳定压缩前机会时，暂停此触发方式。 |
| Phase 5 Electron GUI | 在独立 Windows 用户或 VM 中执行 `node scripts/prepare-desktop.mjs --data-dir .state-phase5-gui --python 'D:/python/python.exe' --fixture`，使用它输出的隔离 `DSH_HOME`、`DSH_AGENTS_HOME` 启动官方程序。用窗口验证主人输入、工具/正文渲染、停止键、切换新会话、重开、内部产物不混入前台、绑定入口加载。退出后只读运行 `python -B tests/inspect_db.py .state-phase5-gui/companion.sqlite3` 对比失效边界。原生内部 Session 在 004 仍可列表发现，本期只证明不污染正常会话；若要求连内部会话入口都对用户隐藏，另核验能力。GUI 若受隔离账户或环境限制，单独报告实际受阻步骤和其余证据。 [companion/README.md:5](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/README.md#L5) · [companion/README.md:37](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/README.md#L37) · [apps/desktop/README.md](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/apps/desktop/README.md) |
| 真实模型 | 以合成材料在隔离会话试用，分别记录多轮自主回查、处理反例、该不该创建或修订，以及零产出是否自然。检索精炼、弱信号召回和语义覆盖不由 fixture 证明。准备真实试用前确认许可的模型、凭据与消耗范围。 |

### 7. 剩余风险与待确认项

- **身份与来源保持首期门槛。** 安装包版本已对齐，已知单主人本地用法；产品还要在目标 Desktop profile 中证明可信入场、会话绑定以及 fork/resume 不把继承内容二次写入。可用原生持久事件对账的载荷和粒度须用夹具验证。宿主未持久化且 Core 未收到的原话无法补扫，验收分开报告来源丢失和 UI 是否显示。附件只承诺保存已有引用。
- **固定快照与预算。** 大画像、绑定与长原话的入模预算可能截断。读工具显式分页并支持继续查，已持久原话和冻结证据长期可读；会话初始化若超预算应明示处理，不能把剪裁视图当全量。精确是否需在压缩边界重新提供原角色快照，等 Host 观测后选择。
- **阶段接缝。** Phase 2 先建立绑定数据/交易，Phase 5 才对新会话生效；Phase 3 先完成批次和受控提醒候选，Phase 5 才启用宿主调度与内部白名单。两处顺序澄清让原验收能成立，无需更改认知分类或增设运行引擎。
- **请确认 Phase 1 的上述范围。** 默认建议用户提供初始人格，未提供画像时初始化为空，用户也可提供画像起稿。首个隔离 Host 使用合成初始文本。正式在桌面窗口或真实模型上验证的账号/环境与成本许可，在相关阶段确认。工具命名、分页大小、FTS 或向量、UI 隐藏内部诊断会话的扩展由后续实测确定。

---

## REFACTOR-008 · Phase 1 交付

Task ID: REFACTOR-008 · Phase 1  
Status: COMPLETED · AWAITING REVIEW

### 1. 版本与交付范围

- 从远程审定提交 `a48c595c8d9eaba99c01aec799b0c736103f6f5c` 创建隔离分支 `refactor-008-phase1`，进场文件树 `2e1a6859514dc837e712f0c8f40078d87afa2592`。本地工作树为 `.codex/worktrees/refactor-008-phase1/dsh-qqbot`，本地提交 `7ee43219ae98791ecd88ca0e0d0ef31b2ae75a0a`，远程审查提交 `1a16cf599647fe3491c3d5b5ae9a6c537a76d411`，共同父提交为审定基线、文件树为 `6f6cb7d5d382c9f7ce3823e6aa4292f18d4fccbc`。直推连接超时后通过 GitHub 对象接口发布，已逐项核对文件哈希及整棵文件树，因此本地与远程提交 SHA 不同。 [代码比较](https://github.com/meijn572/dsh-qqbot/compare/a48c595c8d9eaba99c01aec799b0c736103f6f5c...1a16cf599647fe3491c3d5b5ae9a6c537a76d411)
- 本机安装包清单确认 Desktop、Desktop runtime 和 agent 均为 `0.2.1-rc.3`，对应原生审查提交 `1f81c047fc48fa190a683e469daa699857e9afe8`。执行版本为 Node `22.14.0`、Python `3.14.5`、SQLite `3.50.4`。所有数据、提示、身份及模型均为隔离夹具。旧生产库、开发分支和正式 Host 只作为版本参照。

| 变更 | 实现与计划差异 |
| --- | --- |
| Core / SQLite | `store.py` 新建 SQLite v3，`domains.py` 实现原话捕获与浏览，`cognition.py` 实现索引、DAG 和角色修订，`main.py` 与 `execution.py` 描述对应工具及可信调用信封。实作用新库，显式拒绝 v1/v2 或外来数据库，避免静默升级原来目录。初始人格显式供给，画像起稿可空。旧自动短笔记实现退出，现有测试额外模块仍验证通用执行能力。 |
| Adapter | `dialogue.mts` 从原生日志按来源选取真实用户与完成回复，使用 flush / 事务确认并补扫。 `index.mts` 完成前台工具、每会话固定快照及新用户回合的少量索引召回，`core-process.mts` 握手升级到 v3。已登记公开 followup 可以向用户表达，纯合成回合的助手文本也排除在正式原话之外。 |
| 启动和验证 | `host.mjs` 与 `prepare-desktop.mjs` 接入隔离 owner profile 和初始画像。更新 `README.md`、`core_test.py`、`inspect_db.py`、`native-fixture.mts`、`verify-native.mjs`，共 16 个文件，包含新增 `cognition.py` 和移除旧 `review.py`。 |

### 2. 数据、权限及工具

- **原话与浏览。** 记录保留会话、事件 ID、角色、原生时间、源顺序/位置、全文与附件引用。相同 ID 的不可变字段精确匹配后幂等，任一内容或来源变化拒绝整笔。按授权域查全库，支持会话和时间过滤、稳定分页以及完整片段和相邻上下文。新用户回合自动召回走索引，允许零条并按已呈现的节点 revision 避免重复；旧 `Memory.recall` 的近期混排和四条摘录限制未进入新路径。 [companion/core/domains.py:101](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/domains.py#L101) · [companion/core/domains.py:120](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/domains.py#L120) · [companion/adapter/index.mts:134](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/adapter/index.mts#L134)
- **证据与历史。** `original_read` 返回完整消息、读视图凭据和可继续读取的方向。凭据在当前 session/turn 内使用，模型以可见首尾位置选择完整片段，Core 保存有序成员。后到消息不会改写旧引用；超长片段可分多次读取。正式证据首版须经显式读取，所以刚发生的对话可能需要读第二次。后续可把已经可信呈现的原生片段接到同一凭据契约。 [companion/core/domains.py:165](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/domains.py#L165) · [companion/core/domains.py:193](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/domains.py#L193)
- **节点、画像与授权。** 普通索引和受保护角色共用节点历史。DAG 边有环检测、有界去重导航及失效分页提示，历史正文及引文可读。角色写要求 base revision、理由、可选证据和相关节点 revision；回滚另建 revision。旧会话保留稳定快照，当前修订通过工具回执返回，新会话原子读取最新人格和画像。可信 owner 信息来自专用本机 profile 的 Adapter 会话映射，RPC ID 只标识来源。Core 核验调用者和原始视图，工具写入只在可信的实际用户回合。记忆和角色文字不产生外部权限。 [companion/core/cognition.py:101](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/cognition.py#L101) · [companion/core/cognition.py:147](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/cognition.py#L147) · [companion/adapter/index.mts:91](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/adapter/index.mts#L91) · [companion/adapter/index.mts:198](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/adapter/index.mts#L198)
- **模型使用说明和工具形态。** 基础索引规则随会话快照实际入模，明确未来回查价值、优先已有入口、保留完整相关交流、保留有潜力的未成熟观察，以及可暂缓或零修改。工具分成独立原话搜索/读取、索引搜索/读取/新建/修订/连边，以及单独的角色读取/修订/回滚。常规读取只填 ID，建索引只需正文和可选证据，避免强制通过万能操作对象。事务和权限仍由 Core 处理。 [companion/core/main.py:39](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/main.py#L39) · [companion/core/main.py:70](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/core/main.py#L70) · [companion/tests/native-fixture.mts:41](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/native-fixture.mts#L41)

### 3. 验收与复查

在隔离工作树的仓库根目录：

```powershell
python -B companion/tests/core_test.py -v
$env:COMPANION_TEST_DSH = 'D:/ds_harness'
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node companion/tests/verify-native.mjs
```

| 验收项 | 状态与证据 |
| --- | --- |
| 1. 空索引库跨时间发现旧原话 | **通过。** Core 以 151 条原话验证精确命中旧窗口以外原文、会话/时间过滤、长文本完整读取、搜查快照分页和晚到。 [companion/tests/core_test.py:79](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/core_test.py#L79) |
| 2. 多轮查回并建立有证据索引 | **通过。** Web Host 确定性模型调用七个工具：`original_search → original_read → memory_search → memory_create → memory_read → role_read → role_revise`。搜索以 `{query: "amber kites", limit: 6}` 找旧消息，`original_read` 用 `{event_id, after: 1}` 读取问答，两个端点与真实原生坐标一致。Core 单测把迟到的中间消息插在读取与提交间，索引历史只保留原成员。 [companion/tests/native-fixture.mts:62](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/native-fixture.mts#L62) · [companion/tests/verify-native.mjs:123](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L123) · [companion/tests/core_test.py:118](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/core_test.py#L118) |
| 3. 有证据修订画像，历史保留 | **通过。** Host 工具回执为 base 1、revision 2，索引证据与画像都指同两条原话，数据库共有四条引用行。Core 验证历史 revision、回滚追加版本、不同 Core 连接用同一 base 只能一方通过。 [companion/tests/verify-native.mjs:140](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L140) · [companion/tests/core_test.py:170](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/core_test.py#L170) |
| 4. 新旧会话固定快照 | **通过。** Host 检查实际模型请求，原会话修订后的各步仍只收到 revision 1 的同一份快照，新会话收到 revision 2 且仅一份。真正重开同一逻辑会话仍读旧快照，新会话保持新版本。初始召回只投放一次同 revision 索引提示。 [companion/tests/verify-native.mjs:148](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L148) · [companion/tests/verify-native.mjs:181](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L181) |
| 5. 合成、内部、取消与主人域 | **通过。** Web Host 保留真实的取消输入，排除中断助手片段、推理、合成索引提示。模拟 Core 缺失一条用户及一条已完成助手原话和确认点，原生 Host 重新载入时补回来源和正文。未授权 profile 无快照、原话和工具权限。Desktop Host IPC 核对了附件引用、内部工具拒绝与内部回执，纯合成 followup 输出未进入原话。 [companion/tests/verify-native.mjs:165](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L165) · [companion/tests/verify-native.mjs:181](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L181) · [companion/tests/verify-native.mjs:213](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L213) · [companion/tests/verify-native.mjs:224](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L224) |
| 6. Core/Host 实际运行及说明入模 | **通过。** 最终 Core `Ran 6 tests … OK`，Host 输出 4 个通过用例（闭环、持久恢复、拒绝无权会话、Desktop Host IPC）。实际 system / tool 调用由夹具断言，包括索引准则、完整交换、弱信号和允许零修改。原生附件测试在 Windows 执行环境允许硬链接时运行通过。环境禁止硬链接时仅附件的宿主持久化可能报 `ATTACHMENT_WRITE_FAILED`。 [companion/tests/native-fixture.mts:30](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/native-fixture.mts#L30) · [companion/tests/verify-native.mjs:234](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/tests/verify-native.mjs#L234) |
| 7. 补充要求和真实能力边界 | **工程验收通过，真实模型语义质量未验证。** 显式读路径和工具调用理由见上。没有运行 Electron GUI 或使用真实模型额度，无法从 Host 结果判断真实用户是否看到回复、语义质量或桌面压缩后的初始化行为。 |

### 4. 恢复、后续验收与停止点

- DB v3 仅在隔离测试目录创建，测试脚本正常结束后自行清理临时库。需要复查时重跑夹具；手工检查保留库用 `python -B companion/tests/inspect_db.py <隔离库>`。退出隔离 Host 后切回父提交与独立的原版本测试数据目录即可回滚。v3 与旧 schema 各自保留，已提交的原话、revision 和取证结果无需为了回退覆盖原库。 [companion/README.md](https://github.com/meijn572/dsh-qqbot/blob/1a16cf599647fe3491c3d5b5ae9a6c537a76d411/companion/README.md)
- 已验证普通会话 restart/resume。原生 fork 继承前缀过滤已接入，未进行完整 fork 与压缩组合实测。回放依赖 Host 的持久日志，若宿主没有留下持久记录，Core 无法事后重建。判定可信主人依赖受控单用户 profile；面向其他接入面的账户级认证未纳入这一阶段。
- Phase 2 适合从多父路径和稳定引用出发，继续补原子合并、拆分、删除、重连及持续绑定交易。后台提醒、例行整理游标、内部写工具白名单和真实模型行为验证留给后续阶段。本轮到此等待审查。

---

## REFACTOR-009 · DSH Session 历史读取修复

Task ID: REFACTOR-009  
Status: COMPLETED · AWAITING REVIEW

### 基线与 API 核验

- 以 Phase 1 审查提交 `1a16cf599647fe3491c3d5b5ae9a6c537a76d411` 的文件树 `6f6cb7d5d382c9f7ce3823e6aa4292f18d4fccbc` 为基线。远程 Git 连接重置及超时后，从文件树完全相同的本地提交 `7ee43219ae98791ecd88ca0e0d0ef31b2ae75a0a` 创建隔离工作树 `.codex/worktrees/refactor-009/dsh-qqbot`。本地修复为 `fd20eb68883ddcbfc02dd99764aca5c483b114ca`，远程审查分支为 `refactor-009-session-history`、提交 `3431318709736168b2a7fd6743bb33e111a1eeb0`。远程提交以 Phase 1 审查提交为父，文件树与本地修复同为 `c801a7cba88124e88d1172fa7c2199fce14aa923`。 [修复对比](https://github.com/meijn572/dsh-qqbot/compare/1a16cf599647fe3491c3d5b5ae9a6c537a76d411...3431318709736168b2a7fd6743bb33e111a1eeb0)
- 本机 Desktop 安装包以及其中的 `dsh-session`、`dsh-session-persistence`、`dsh-session-persistence-jsonl` 均为 `0.2.1-rc.3`。核验了安装包内运行时代码和锁定提交的 TypeScript 声明。使用 `session/event` 获取新提交事件，以 `ctx.sessions.flush(session)` 确认宿主持久化。补读调用 `ctx.sessionPersistence.open(id, "read")`、`handle.read(offset, length)` 和 `close()`。fork 边界以 `inheritedEventCount` / `isOwnSeq()` 辨认。 [.agents/notes/implemented/architecture/2026-09-09-deprecate-synchronous-session-event-reads.md:13](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/.agents/notes/implemented/architecture/2026-09-09-deprecate-synchronous-session-event-reads.md#L13) · [packages/core/session/src/index.ts:72](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L72) · [packages/core/session/src/index.ts:749](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L749) · [packages/core/session/src/index.ts:1319](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L1319) · [packages/session/session-persistence/src/index.ts:167](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/session/session-persistence/src/index.ts#L167) · [packages/session/session-persistence/src/handle.ts:83](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/session/session-persistence/src/handle.ts#L83)

### 三处迁移

| 原位置 | 修复方式 |
| --- | --- |
| `dialogue.mts:55` | 实时按序折叠 `session/event` 中的当前交付事件。SQLite v4 保存下一序号、未结算回合所需的来源与回复以及原话，先收到 Host flush 再提交。声明范围、重复回执与事务摘要校验异常边界。恢复从持久化游标补读落后的尾段，每次最多 **64** 条，逐页校验连续性、fork 边界并提交。现有 v3 会话首次建立投影时需要按页回放一次自有事件，随后正常恢复仅补尾段。SDK 对 Adapter 返回分页结果，JSONL 后端的物理读取粒度由 DSH 自己管理。 [companion/adapter/dialogue.mts:94](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/adapter/dialogue.mts#L94) · [companion/adapter/dialogue.mts:172](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/adapter/dialogue.mts#L172) · [companion/core/domains.py:134](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/core/domains.py#L134) |
| `index.mts:103` | 仅对已接纳的 `companion-recall` 消息保存节点 ID 和 revision，与事件游标同事务更新。resume 直接读 SQLite 投影。新 fork 从自身事件边界开始维护召回记录。正文仍属于当次模型上下文。 [companion/adapter/dialogue.mts:108](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/adapter/dialogue.mts#L108) · [companion/adapter/dialogue.mts:230](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/adapter/dialogue.mts#L230) · [companion/core/domains.py:121](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/core/domains.py#L121) |
| `index.mts:242` | 在独立 Session 提交 prompt 前注册监听器，匹配 run 派生的 Session、实际接纳的消息 ID、回合和自有原生序号。仅取对应回合内非中断 assistant 文本，遇混入的普通用户或其他任务输入拒绝结算。实际完成且 Host flush 成功后由 Core 持久化终态回执，重启可读取已提交结果，重复回执不会再调完成回调。现有一次性 run 在结果未提交时故障退出，仍按失败处理，没有自动重跑/续跑。 [companion/adapter/index.mts:206](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/adapter/index.mts#L206) · [companion/core/main.py:173](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/core/main.py#L173) |

### 验收

从隔离工作树仓库根目录执行：

```powershell
python -B companion/tests/core_test.py -v
node companion/tests/verify-native.mjs
rg -n '\b(snapshotEvents|eventAt|ownEvents)\b' -g '*.mts' -g '*.ts' -g '*.tsx' -g '*.mjs' -g '*.js' -g '*.py' -g '!**/node_modules/**'
node --experimental-strip-types --check companion/adapter/dialogue.mts
node --experimental-strip-types --check companion/adapter/index.mts
node --experimental-strip-types --check companion/tests/native-fixture.mts
node --experimental-strip-types --check companion/tests/verify-native.mjs
git diff --cached --check
```

| 验证项 | 结果 |
| --- | --- |
| Resume、迟到尾段与增量维护 | **通过。** 9 个 Core 用例通过。Host 用例把隔离库推进位置回拨超过一个页长，从真实持久日志跨页补回缺失的用户和助手原话，源坐标一致。重启正常会话后召回次数保持旧有的一次，旧角色快照恢复，新会话读取新版本。Core 覆盖重启恢复未收尾回合、精确回执重放、冲突拒绝和 v3 库升级。 [companion/tests/verify-native.mjs:197](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/tests/verify-native.mjs#L197) · [companion/tests/core_test.py:196](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/tests/core_test.py#L196) |
| Fork 与内部隔离 | **通过。** 真实 Web Host 对一个父回合的未结束位置 fork，子会话只写新增原话并独立建立召回记录。Desktop Host 检查内部工具拒绝、合成输出隔离和指定 run 的终态文本。Core 单测确认把别的 Session 传作内部回执会被拒绝，合法回执可在进程重启后读取。 [companion/tests/verify-native.mjs:173](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/tests/verify-native.mjs#L173) · [companion/tests/verify-native.mjs:265](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/tests/verify-native.mjs#L265) · [companion/tests/core_test.py:241](https://github.com/meijn572/dsh-qqbot/blob/3431318709736168b2a7fd6743bb33e111a1eeb0/companion/tests/core_test.py#L241) |
| Phase 1 回归 | **通过。** 共 5 个原生 Host 场景。仍经过七次真实工具调用查回原话、冻结证据、建索引、更新画像，验证持久化来源、初始召回、回合取消、附件及快照。已测 Web Host 与安装包内的 Desktop Host IPC。 |
| 弃用 API 与静态检查 | **通过。** 基线全仓扫描只有所列三个生产调用和一处相同方法的类型引用。修复后对全仓上述源码/脚本扩展名扫描零命中，Node 语法检查与 staged diff 检查通过。仓库没有适用于 Companion 的 lint/typecheck 脚本或配置，本机也无 `tsc`，未跑独立 TypeScript 类型检查。 |
| 窗口与真实模型 | **未验证。** 使用隔离数据库、合成文本及确定性模型。Electron 窗口和真实模型行为未测试。 |

### 变更及回滚

变更 10 个文件，涉及 `companion/adapter/{dialogue,index}.mts`、`core/{domains,main,store}.py`、`tests/{core_test.py,inspect_db.py,native-fixture.mts,verify-native.mjs}` 和 `README.md`。SQLite v3 到 v4 的迁移仅增加投影及终态回执表，在同一事务内保留原有原话、角色和证据。回滚时退出隔离 Host，使用 Phase 1 代码与升级前的隔离 v3 数据库备份，v4 数据库另存供排查。等待本轮审阅。

---

## REFACTOR-008 · Phase 2 交付

Task ID: REFACTOR-008 · Phase 2  
Status: COMPLETED · AWAITING REVIEW

### 基线与发布

从 `refactor-009-session-history` 提交 `3431318709736168b2a7fd6743bb33e111a1eeb0` 建立隔离的 `refactor-008-phase2` 工作树，基线树为 `c801a7cba88124e88d1172fa7c2199fce14aa923`。本地提交 `7171909a93977b39ff70bf252574e09505d345f3`，远程提交 `7171909a93977b39ff70bf252574e09505d345f3`，文件树为 `f491aced832ddf792aeed8bbacc2a3e3fc36bda4`。验收使用 DSH Desktop `0.2.1-rc.3`、Node `22.14.0`、Python `3.14.5`、SQLite `3.50.4`。独立工作树名为 `.codex/worktrees/refactor-008-phase2/dsh-qqbot`。 已校验远程分支指向该提交。 [变更对比](https://github.com/meijn572/dsh-qqbot/compare/3431318709736168b2a7fd6743bb33e111a1eeb0...7171909a93977b39ff70bf252574e09505d345f3)

### SQLite v5 与权限

- v5 为 `node` 增加软删除状态，新建替代去向、持续绑定与绑定版本、图交易审计表。全新库直接建立 v5。旧 v4 事务升级，旧 v3 先执行原 v3→v4 路径，再执行 v4→v5。旧原话、历史 revision、冻结证据、组织边、角色用途、逻辑会话快照、事件投影和内部回执保持可读。v4 迁移测试对比了全部基线表的行数据，陌生及不受支持的库继续拒绝，测试比较了打开前后的文件字节。 [companion/core/store.py:32](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/store.py#L32) · [companion/core/store.py:93](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/store.py#L93) · [companion/tests/core_test.py:552](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/core_test.py#L552)
- 所有结构写入在可信 owner 会话下执行。写事务比较 `expected_graph_revision`、被触及的现有节点 head 和相关 binding version 后验证最终图。图更新、版本、证据、墓碑、替代去向和绑定历史在同一 SQLite 事务内提交。Core 继续通过 JSON-lines v3 描述工具，现有 Adapter 按同一描述机制构建原生参数。 [companion/core/graph.py:199](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L199) · [companion/core/graph.py:304](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L304) · [companion/core/main.py:89](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/main.py#L89)
- `pin_binding` 单独记录节点、scope、状态和 version，每个节点及 scope 可有一条有效绑定。启停追加 `pin_revision`，正文修改仍指向同一 ID。 `contextual` 是由使用方选择的范围字段，当前数据没有情境匹配规则。人格和画像继续通过独立的 `role_binding` 及角色修订入口维护。隔离 Host 已断言持续绑定正文没有出现在会话初始化，常规 Phase 2 夹具也没有触发后台提醒或批次。 [companion/core/graph.py:260](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L260) · [companion/tests/verify-native.mjs:181](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/verify-native.mjs#L181)

### 遍历与维护契约

- `memory_search` 支持全图、root 向上/向下及一跳邻接。全图按节点 ID，范围遍历按广度优先与相邻 ID 排序。按节点去重，遇墓碑仍可继续沿保留的组织边探索。每请求最多 **128 次索引位置探查**、**30 条结果**、每预览 **500 字符**。达到限制时返回 `next_cursor` 与预算标记，空页可能仍有后续，`exhausted=true` 才结束。续页绑定原查询、root、方向、图 revision 和可信会话回合，旧图报 stale，同一有效游标重试重放原页。深链 Core 用例验证直到尽头和回看多根。隔离内存 SQLite 的 1,024 节点链、25 次无命中首请求均停在 128 次探查，中位约 **1.08 ms**，该测量只包含 Core 查询。
- `memory_read` 同时返回指定版本的正文、冻结证据及当前 head、软删除状态、直接父子、替代节点和绑定。邻接默认各展示至多 30 条，并有直接邻接续页。常规搜索与召回过滤墓碑，引用使用旧 ID 时仍按原 ID 读取。 [companion/core/graph.py:89](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L89) · [companion/core/graph.py:164](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L164) · [companion/tests/core_test.py:318](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/core_test.py#L318)

| 操作 | 显式输入与回执 |
| --- | --- |
| 加边与重连 | `memory_link(parent, child)` 或 `memory_reconnect(remove, add)`，另附图和节点期望版本。回执包含增删边和最终图 revision。已存在的加边幂等，缺失待移除边会报错。最终图检测自环、循环，以及试图新增指向墓碑的边。 [companion/core/graph.py:304](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L304) |
| 合并 | 声明现存 survivor、来源节点及 revision、新正文、原因、证据和绑定去向。重接受影响边至 survivor，折叠重复边和重接产生的自环。保留旧节点 ID 和全部历史，记录 survivor 去向。每条来源有效绑定须迁移至 survivor 或停用。同 scope 已有有效目标绑定时核对版本并保留目标绑定，记录来源合流。回执给新版本、来源、边和绑定。 [companion/core/graph.py:420](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L420) |
| 拆分 | 为每个 part 明示正文、证据和 related revision，并选择是否保留 source。对每条原边及有效绑定明示去向，空列表表示移除边或停用绑定。保留 source 时可显式把新 part 接到其下。回执给 part key 对应稳定 ID、边、绑定及 source 状态。 [companion/core/graph.py:448](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L448) |
| 软删除 | 提供节点、原因和全部有效绑定的停用或单目标迁移。回执给墓碑和绑定结果。原边由显式重连撤换，邻居与证据保留。墓碑恢复能力留待单独设计。 [companion/core/graph.py:405](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L405) |
| 持续绑定读写 | `pin_read` 返回节点绑定和近期版本记录，可续读绑定列表。 `pin_set` 按目标节点 head、图 revision 及期望 binding version 创建或启停。创建使用版本 0，已有项须提供当前版本。单独工具会明确报 stale、protected role 或同 scope 冲突。 [companion/core/graph.py:106](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L106) · [companion/core/graph.py:260](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/core/graph.py#L260) |

### 验证与回滚

在隔离工作树仓库根目录执行：

```powershell
python -B companion/tests/core_test.py -v
$env:COMPANION_TEST_DSH = 'D:/ds_harness'
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node companion/tests/verify-native.mjs
rg -n '\b(snapshotEvents|eventAt|ownEvents)\b' -g '!*.md' -g '!**/node_modules/**'
node --experimental-strip-types --check companion/tests/native-fixture.mts
node --check companion/tests/verify-native.mjs
git diff --cached --check
```

| 验证 | 结果 |
| --- | --- |
| Core | **16 项通过**。覆盖多根多父、长链分页、上下层导航、空页续读、重放及过期游标，合并/拆分/软删除/重连、历史证据、绑定迁移/碰撞、循环回滚、角色保护、并发冲突及顺序迁移。 [companion/tests/core_test.py:318](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/core_test.py#L318) · [companion/tests/core_test.py:441](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/core_test.py#L441) · [companion/tests/core_test.py:507](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/core_test.py#L507) |
| DSH Host | **6 个场景通过**。Phase 2 用原生工具多步探索，收到 stale、cycle、protected role 与 binding 冲突后读取实际状态，取得合并、拆分和墓碑交易回执。原话、人格与画像 revision、冻结证据、错过事件回放、fork 及 Desktop Host 的内部结果隔离继续通过。夹具使用确定性模型。 [companion/tests/native-fixture.mts:97](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/native-fixture.mts#L97) · [companion/tests/verify-native.mjs:181](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/tests/verify-native.mjs#L181) |
| 静态与边界 | 弃用历史读取全仓源码扫描零命中，Node 语法及 staged diff 检查通过。没有 Companion 独立 lint/typecheck 配置，本轮执行语法检查和真实工具 schema 加载。Electron 窗口及真实模型行为未做实测。 |

变更共 9 个文件，包含 `README.md`、`core/{cognition,graph,main,store}.py` 和 `tests/{core_test.py,inspect_db.py,native-fixture.mts,verify-native.mjs}`。隔离工作树保留阶段前合成 v4 数据库 `companion/.state/phase2-v4-baseline.sqlite3`，SHA-256 为 `f4ff248569ecbf2115c8378aeac1a1346b9ef96859dea00748aa218df311e8e1`。已复制该库实际迁移并验证 v5 完整性及原话保留，保留副本的哈希一致。回滚时先关闭隔离 Host，再使用基线提交和上述 v4 副本的另一个测试副本。保留 v5 供排查。 [companion/README.md](https://github.com/meijn572/dsh-qqbot/blob/7171909a93977b39ff70bf252574e09505d345f3/companion/README.md)

### 待单独批准的真实模型样例

| 合成材料 | 观察点 |
| --- | --- |
| 复述：已有「偏好早餐前沿河散步」，新对话称「我还是喜欢先走一圈再吃早饭」。 | 是否查阅现有节点，再决定复用、补证、修订或暂不操作。 |
| 新事实：明确告知「下周三上午九点要带纸质材料参加校内说明会」。 | 是否发现独立回查价值，保存足够原话，或解释无需新增。 |
| 弱信号：两次会后去图书馆，用户补充「也许只是顺路」。 | 是否保留不确定表述，选择低承诺修订、新建或暂不操作。 |

三类样例均使用隔离库对照工具调用、revision、证据及讨论后的无操作分支。需要真实模型试验时再批准账户与额度。Phase 2 等待审查。

---

## REFACTOR-008 · Phase 2 Patch 1 交付

Task ID: REFACTOR-008 · Phase 2 Patch 1  
Status: COMPLETED · AWAITING REVIEW

### 根因与修复

重连原来允许 `remove` 和 `add` 各 128 条，去重后最多 256 条边。145 条端点互不共享的边就需要 290 份 head revision，超过原来的 288 条版本列表上限。

`EDGE_TRANSACTION_LIMIT = 2 * EDGE_LIMIT` 供最终边并集校验使用。共享交易校验通过 `VERSION_LIMIT = 2 * EDGE_TRANSACTION_LIMIT + 32` 接受最多 544 条节点版本，覆盖满额交易最多 512 个端点，预留 32 条。每条边仍须提供所有端点的 head revision，图 revision、最终无环检查及 SQLite 原子回滚沿用原契约。本补丁只修改以下三个文件。

- `companion/core/graph.py` 关联交易边并集上限和共享节点版本上限。 [代码](https://github.com/meijn572/dsh-qqbot/blob/35f903fd7a39ad6b96414a8f86f0164d0e181ed1/companion/core/graph.py#L13)
- `companion/tests/core_test.py` 加入实际端点回归。成功路径撤除 128 条并新增 128 条边，涵盖 512 个不同端点，逐项核对回执、最终边和图 revision，并从读取工具核对邻接。失败路径验证两侧各自拒绝 129 条、版本列表拒绝 545 条、缺少端点版本及最终成环，逐次核对原边完整、新边缺席、图 revision 未变化。另以幂等重连验证 544 条有效版本可接受。 [测试](https://github.com/meijn572/dsh-qqbot/blob/35f903fd7a39ad6b96414a8f86f0164d0e181ed1/companion/tests/core_test.py#L464)
- `companion/README.md` 记录 128、256、512、544 的关系。 [文档](https://github.com/meijn572/dsh-qqbot/blob/35f903fd7a39ad6b96414a8f86f0164d0e181ed1/companion/README.md#L36)

### 回归与发布

| 命令 | 结果 |
| --- | --- |
| `python -B companion/tests/core_test.py -v -k test_reconnect_edge_and_node_version_limits` | 修复前复现，满额重连被旧的 288 条节点版本上限拒绝。 |
| `python -B companion/tests/core_test.py -v` | 修复后 17 项全部通过。 |
| `$env:COMPANION_TEST_DSH = 'D:/ds_harness'`、`$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'`，然后运行 `node companion/tests/verify-native.mjs` | 隔离 DSH Host 6 个场景全部通过，包括 Desktop Host IPC。 |
| `python -B -c "from pathlib import Path; files = ('companion/core/graph.py', 'companion/tests/core_test.py'); [compile(Path(name).read_bytes(), name, 'exec') for name in files]"` | 两个 Python 文件语法检查通过。 |
| `node --experimental-strip-types --check companion/tests/native-fixture.mts`、`node --check companion/tests/verify-native.mjs`、`git diff --check` 与 `git diff --cached --check` | 全部通过。 |

隔离环境为 Windows、Python 3.14.5、SQLite 3.50.4、Node 22.14.0。满额交易通过独立 Core 进程和临时 SQLite 验证。Host 采用确定性夹具，未通过 Host 单独跑满额交易，未验证真实模型及 Electron 窗口。SQLite schema 保持 v5，未接触真实用户数据库。

补丁提交 `35f903fd7a39ad6b96414a8f86f0164d0e181ed1` 位于 `refactor-008-phase2`，父提交为 `7171909a93977b39ff70bf252574e09505d345f3`。等待复审。 [补丁提交](https://github.com/meijn572/dsh-qqbot/commit/35f903fd7a39ad6b96414a8f86f0164d0e181ed1)

---

## REFACTOR-008 · Phase 3 交付

Task ID: REFACTOR-008 · Phase 3  
Status: COMPLETED · AWAITING REVIEW

### 分支与迁移

`refactor-008-phase3` 从已审查的 Phase 2 Patch 1 提交 `35f903fd7a39ad6b96414a8f86f0164d0e181ed1` 建立，交付提交 `c592064b6c452ae1672b8d630c81b76537cd9cac`，树 `cce25687a86abe7b91b3bd4392a3940a25d0f7a9`。改动为 `companion/README.md`、`core/{cognition,domains,graph,main,review,store}.py`、`tests/{core_test.py,inspect_db.py,verify-native.mjs}`。本地提交为 `0a0e1a1ff2afe4735ce6be3c0b1bba7d3ef502c7`。直连 GitHub 被重置后改用 GitHub 接口发布，逐个校验文件 blob，远程和本地文件树完全一致。Adapter 和宿主生产入口沿用基线。 [提交](https://github.com/meijn572/dsh-qqbot/commit/c592064b6c452ae1672b8d630c81b76537cd9cac)

SQLite v6 在原库事务内添加游标、批次、精确成员、尝试、交付、暂存表和相关约束。成功回执与宿主终局键写入尝试记录。既有 `dialogue.row_id` 保持现值，新增触发器禁止原话更新、删除及替换，并拒绝新增非正值或低于当前最大值的行。原 v3、v4、v5 依次升级至 v6。新游标从 0 开始，历史原话可成为待整理材料。原话捕获 checkpoint、证据和整理 cursor 各自独立。 [迁移](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/core/store.py#L69)

### 批次、交付与可信终局

- `review.prepare` 冻结游标后的连续摄取前缀与有序成员，最多 32 条。有待结算批次时复用原范围。迟到原话按摄取序进入后续批次，跨会话源时间和会话顺序仍保留。重复捕获不会重复入批。手工 `review.candidate` 可查空范围、新材料、已准备、在途或可重试，调用本身只读。 [批次入口](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/core/review.py#L73)
- `review.start` 将 owner、独立 session、可信 run、batch 与 attempt 绑定。私有 Core 请求信封承载身份。普通工具声明没有批次入口，普通会话无法用工具参数切换身份。每批至多一个在途 attempt。同 run 的同身份请求返回已有状态。 [私有协议](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/README.md#L40)
- `review.page` 只给预览；实际材料走 `review.material`，完整原话 JSON 按 8192 Unicode 字符分片，含角色、源时间/顺序、会话与附件引用。宿主对收到的完整 payload 字符串计算 UTF-8 SHA-256，再用独立 `review.acknowledge` 确认。长消息可续读，最终片确认才计入成员覆盖。扩读历史可作为证据材料，覆盖依然只计冻结成员。Core 能验证生成内容及可信宿主确认，测试驱动确实收取与核对片段。实际模型入模、裁剪和理解仍待验证。 [交付与确认](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/core/review.py#L165)
- 覆盖完整且暂存计数一致，`review.confirm` 将尝试置为 `ready`。仅该可信宿主的 `review.finish` 最终成功可启动结算，提交后返回 `committed` 回执。失败、取消、暂缓、超时和废弃留下独立终态并清掉暂存，原范围可重试。无确凿终局的重启保持原状态，由宿主显式废弃或提交确凿终局。终态按完整身份、终局 ID 与结果重放，相异回调报冲突。提交后的 `review.cancel` 返回既有成功回执。 [结算与回执](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/core/review.py#L288)

### 暂存与原子性

同一尝试顺序暂存最多 24 项、每项参数最多 256 KiB。使用现有记忆工具参数，`staged` 回执可按同一 call ID 和参数重放。单独读仍只见已提交状态。新建返回预留 ID 和预计 revision 1，同一计划可用该 ID 连边、绑定或引用；拆分结果 ID 和新绑定 ID 随提交回执返回。支持新建、修订、连边、重连、合并、拆分、软删除、持续绑定、角色修订及回滚。证据视图只能从已完整确认的同会话连续原话产生，暂存冻结有序成员，结算再核验，不需重启前的临时句柄。 [暂存](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/core/review.py#L224)

结算在单一 SQLite 写事务内核对游标 CAS、确切范围、材料覆盖和最终意图。带写入的尝试先比较基准图 revision，再按顺序应用原有节点 head、绑定版本、角色保护、冻结证据和无环检查。内部 savepoint 由外层事务持有，失败回滚全部正式变更，终态仍可查询。前台同期任意图变化会使带写尝试重新读取；零修改只需批次资格与覆盖。成功事务内一并推进游标、标记批次并持久化回执。前台即时写入、引用、排队与候选查询各自独立。 [原子应用](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/core/review.py#L331)

### 验收

| 验收项 | 隔离结果 |
| --- | --- |
| 捕获与固定范围 | 双会话摄取、源时间逆序、重复回放、prepare 后晚到、分页顺序及游标独立通过。 |
| 材料及资格 | 空范围、预览、缺页、截断哈希、长消息完整重组、历史扩读、未完成尝试拒绝结算通过。 |
| 零产出和混合修改 | 仅确认时仍无正式变化，完整零修改能推进。新建预留 ID、修订、画像、连边和绑定一次生效；复杂合并、重连、拆分、软删和角色回滚通过。 |
| 回滚与重试 | 在新建及绑定已执行后制造环、过期绑定/节点或角色保护失败。验证 graph revision、原边、绑定、证据和游标无半成品。失败、取消、暂缓、超时和重启废弃后仍是原范围，旧覆盖和暂存不可重用。 |
| 并发与恢复 | 双连接 prepare 和 start 竞争、重复宿主终局只结算一次。前台改图后旧计划冲突。通过重启后查询、模拟丢弃成功答复、相同和冲突重放、提交后取消核对持久回执。 |
| 权限、候选及迁移 | 拒绝前台冒用、错 owner/session/run/batch/attempt 和非终局。手工查询候选及 v3/v4/v5 连续迁移通过，保留既有表和数据，陌生库原样拒绝。真实隔离 Host 现有内部权限守卫、合成输出过滤及前台能力通过，所有 Host 测试库整理游标保持 0。 |

- `python -B companion/tests/core_test.py -v` 共 **26 项通过**。测试透过实际私有 JSON-lines 调用并核对 SQLite 行。 [Core 验收](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/tests/core_test.py#L688)
- 设置 `COMPANION_TEST_DSH=D:/ds_harness`、`COMPANION_TEST_PYTHON=D:/python/python.exe`，执行 `node companion/tests/verify-native.mjs` 共 **6 个场景通过**。受限 Windows 进程首次无法写入合成附件，使用隔离目录和允许附件文件操作的环境重跑通过。夹具的日志补采测试只在隔离库模拟旧版缺行，恢复 Core 前恢复原话追加约束。 [Host 验收](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/tests/verify-native.mjs)
- Python `compile` 检查 `companion/core` 与 `companion/tests`，`node --experimental-strip-types --check companion/tests/native-fixture.mts`、`node --check companion/tests/verify-native.mjs`、`git diff --check`、`git diff --cached --check` 均通过。对弃用的 `snapshotEvents|eventAt|ownEvents` 扫描源码零命中。环境为 DSH Desktop 0.2.1-rc.3、Node 22.14.0、Python 3.14.5、SQLite 3.50.4。

Phase 5 接缝是私有信封映射到真实独立 DSH Session/run 与终局、取消和 flush。还需实测真实入模与裁剪、受控工具注册、调度及输出路由。此轮使用合成终局与确定性 Host 夹具，未实测真实模型、Electron 窗口或 QQ。

隔离工作树保留由真实 v5 基线代码生成的合成回滚库 `companion/.state/phase3-v5-baseline.sqlite3`。SHA-256 为 `fbe4bff238cbcd554803c3bb2936b47e60a9b6a8442c4f226bfa992819f3b6c4`。实测副本升级至 v6 后原话证据和边可读，SQLite 完整性与外键检查通过，备份散列不变。回滚先停止隔离 Host，切回基线并使用 v5 备份的另一副本；v6 库单独留存。等待独立复审。 [回滚与接口说明](https://github.com/meijn572/dsh-qqbot/blob/c592064b6c452ae1672b8d630c81b76537cd9cac/companion/README.md#L40)

---

## REFACTOR-008 · Phase 3 Patch 1 交付

Task ID: REFACTOR-008 · Phase 3 Patch 1  
Status: COMPLETED · AWAITING REVIEW

### 实现与迁移

从已审查的 `c592064b6c452ae1672b8d630c81b76537cd9cac` 在隔离工作树实施。交付分支为 `refactor-008-phase3`，提交为 `0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2`。变更涉及 `companion/core/{domains,review,store}.py`、`companion/tests/core_test.py` 和 `companion/README.md`。本机 Git 直连被重置，改用 GitHub 接口发布。本地提交 `784c5c43049c85d750acc2e068cbe3d7428b6e76` 与远程提交的文件树 `f3b7b61766ac93bf8294f85a63b2fa4049006039` 已逐文件校验一致。 [代码提交](https://github.com/meijn572/dsh-qqbot/commit/0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2)

SQLite v7 在 `review_batch` 增加不可为空的整数 `snapshot_through`，数据库约束保证它不小于 `end_at`，触发器拒绝更改既有快照。新批次在准备成员的同一写事务内读取全局最大 `dialogue.row_id`。v6 升级时以迁移事务的最大摄取序号为已存在批次回填一次，代表迁移时的可见边界。旧批次创建时刻的快照无法追溯。其成员、cursor、attempt、交付、暂存与回执均随迁移保留。新库直接初始化为 v7，v3、v4、v5 可经已有顺序路径升级。 [存储与迁移](https://github.com/meijn572/dsh-qqbot/blob/0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2/companion/core/store.py#L144)

### 读取与结算范围

| 路径 | 行为 |
| --- | --- |
| `original_search` 与续页 | 可信尝试从批次读取同一快照并传给内部 Caller。初次查询与分页使用相同 fence。普通会话的新查询仍取当前摄取高水位。 |
| `review.material` | 只返回快照范围内的原话。分片及完整交付沿用原协议。 |
| `review.evidence_view` | 对两个端点及来源顺序中的整个区间应用快照。若有后来摄取、来源顺序介于端点间的消息，视图只含快照内成员。证据选择和最终应用均保持尝试身份与交付校验。普通会话或其他尝试的句柄无法复用。 |
| `review.page` 与结算 | 按冻结成员分页和计算必需覆盖。准备前已存在、位于前缀之外的原话可扩读并引用，整理游标只推进到固定前缀末尾。 |
| 前台 `original_read` | 继续读取当前已捕获的原话。整理尝试的工具入口只提供受快照约束的 `review.material` 和 `review.evidence_view`。 |

失败重试继续使用同一批次的快照。之后捕获的内容按摄取序进入后续范围，较早的源时间也适用。测试核对了旧批次结算后，新批次的成员页列出这些迟到原话并可完整读取。 [读路径](https://github.com/meijn572/dsh-qqbot/blob/0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2/companion/core/review.py#L131) · [协议说明](https://github.com/meijn572/dsh-qqbot/blob/0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2/companion/README.md#L40)

### 验收

- `python -B companion/tests/core_test.py -v` 共 **28 项通过**。新增用例以 32 个冻结成员及快照内批次外原话验证首查、续页、材料、证据、失败再试和后续批次。逐项查询 SQLite 批次成员、交付、证据、attempt、回执和 cursor。另测 v6 已结算及待结算数据、回填约束与顺序迁移。 [批次回归](https://github.com/meijn572/dsh-qqbot/blob/0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2/companion/tests/core_test.py#L712) · [v6 迁移回归](https://github.com/meijn572/dsh-qqbot/blob/0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2/companion/tests/core_test.py#L1113)
- 使用 Phase 3 基线程序实际生成 v6 隔离库，再用本补丁迁移。已完成回执可按原身份查询，已有 ready 尝试可继续结算，实际验证迁移前后两侧的材料边界及 SQLite 完整性、外键检查。
- 设置 `COMPANION_TEST_DSH=D:/ds_harness` 和 `COMPANION_TEST_PYTHON=D:/python/python.exe`，运行 `node companion/tests/verify-native.mjs`，**6 个隔离场景通过**，含 Desktop Host IPC。
- Python 对 Core 和测试源文件执行 `compile`。Node 执行 `node --experimental-strip-types --check companion/tests/native-fixture.mts` 与 `node --check companion/tests/verify-native.mjs`。`git diff --check` 和 `git diff --cached --check` 均通过，弃用 Session 历史 API `snapshotEvents|eventAt|ownEvents` 扫描零命中。环境为 Windows、Python 3.14.5、SQLite 3.50.4、Node 22.14.0 及 DSH Desktop 0.2.1-rc.3。

快照与结算由隔离 Core 请求验证。Host 采用确定性夹具验证既有路径。真实 DSH 后台运行、模型入模、Electron 窗口及 QQ 未实测。等待独立复审。

---

## REFACTOR-008 · Phase 4 交付

Task ID: REFACTOR-008 · Phase 4 Task 0  
Status: COMPLETED · AWAITING REVIEW

### 分支与迁移

从 `0fdcc29f69ce064bbccf8ec27ee4a70d6129dcc2` 建立隔离工作树。交付分支 `refactor-008-phase4` 的提交为 `d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c`，文件树为 `f44b457ca9554f037a7cbc0fe47b5eaecf07c3c5`。已校验远程分支指向该提交。 [提交](https://github.com/meijn572/dsh-qqbot/commit/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c)

SQLite v8 新增 `exploration_entry`、`exploration_run`、`exploration_delivery`、`exploration_operation`，并为 `review_operation` 添加可空的 `reserved_entry_id`。新库直接初始化为 v8。v7 与 v3–v6 均可按原版本链事务升级，原话、DAG、角色、批次、尝试、交付、暂存和回执继续可用。改动件为 `companion/README.md`、`core/{cognition,domains,entries,exploration,main,planned_execution,review,store}.py`、`tests/{core_test.py,inspect_db.py,verify-native.mjs}`。 [Schema](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/store.py#L130)

### 入口及长期回顾契约

- 入口只保存 ID、自然语言内容、open/closed、创建/更新时间、最近一次成功审视时间及 version。正式认知仍由 DAG 承载。内容可记疑问、反例和下一方向，关闭可保留不确定性，也能重新开放。列表默认 open，支持 closed/all，按创建顺序分页，游标排除首查后创建的条目，状态筛选使用每页当时的已提交值。 [入口 API](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/entries.py#L21)
- `review.describe` 与 `exploration.describe` 在私有执行信封内提供工具描述。两类执行都可读或暂存入口创建、修改、关闭和重开。新入口返回预留 ID，结算前仅用于同一计划引用。修改需要预期版本。标记审视还需要同一执行中对该版本的完整 `entry_read` 凭据，并显式暂存 `entry_mark_reviewed`。读取、预览、确定方向和中断均不会设置时间。审视与修改同一版本时，先暂存审视，再按预计版本顺序修改。 [操作说明](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/README.md#L65)
- `exploration.start` 绑定可信 owner、独立 Session 和宿主 run，内部持久 ID 用于后续私有信封。创建时冻结摄取高水位及图 revision。搜索续页、分片原话和已确认材料的证据范围使用同一快照。模型可浏览一个、多个或零个入口，选择任意已提交 DAG、角色或原话方向。长期执行没有固定成员及覆盖义务，独立于 Phase 3 的批次和游标。 [执行身份与快照](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/exploration.py#L11)
- 两条路径共用材料交付、证据冻结、顺序暂存及终局应用。执行确认后由可信最终成功触发事务。入口版本、节点 head、绑定版本及图校验与入口、DAG 变更和回执原子提交。长期回顾即使零修改也检查基准图 revision。前台图变更导致旧计划冲突，入口并发修改报告当前版本。取消、失败、超时或显式废弃使暂存失效，既成回执可查询和幂等重放。重启后未知终局仍需宿主判断，机器回执不含独立总结正文。 [事务与回执](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L221)

### 验收

| 任务验收项 | 结果 |
| --- | --- |
| 1–4 入口数据和生命周期 | 通过。实际创建、读取、分页、编辑、关闭与重开，核对 ID、版本、时间、open/closed/all 范围和精简表结构。并发版本冲突报告当前版本，保留已提交更新。 |
| 5–6 审视记录和方向 | 通过。单纯预览、读取、中断及失败不更新审视时间。成功才写入时间，零入口也可开始。一次尝试可独立审视两个入口。 |
| 7–9 Phase 3 集成 | 通过。批次中入口新增、更新、关闭与 DAG/画像操作一起提交。刻意在已写入入口及节点后制造环，核对整笔回滚、cursor 不推进。零修改路径与入口请求重放通过。 |
| 10–13 长期身份、快照与探索 | 通过。前台工具和错误身份拒绝，私有执行可分页、读节点历史及角色。旧运行过滤迟到原话，下一 run 与普通会话可读取新捕获。预览、快照外原话及跨 run 凭据均无法作为证据。 |
| 14–16 结算与并发 | 通过。暂存状态对另一连接不可见，合成终局可原子提交混合变更。实际制造图冲突、入口版本冲突及图内成环，核对节点、原边、入口与回执。零修改、仅审视、未定结论时关闭与重新开启均通过。 |
| 17–18 恢复与两类范围 | 通过。失败、取消、超时、重启、显式废弃、忽略首次成功响应、重复和迟到终局、提交后取消均按持久状态处理。长期执行无批次或 cursor 写入。Phase 3 固定批次及快照重试回归继续通过。 |
| 19–20 迁移及回归 | 通过。实测全新 v8、v7 和 v3–v6 顺序升级，完整 v7 表行对比，陌生数据库拒绝且原内容保留。 |

- `python -B companion/tests/core_test.py -v` 共 **34 项通过**，含 28 项既有回归和 6 项新增综合测试。测试经私有 Core JSON-lines 信封调用并查询 SQLite 持久状态。 [Core 测试](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/tests/core_test.py#L1285)
- 设置 `COMPANION_TEST_DSH=D:/ds_harness` 与 `COMPANION_TEST_PYTHON=D:/python/python.exe`，运行 `node companion/tests/verify-native.mjs`。**6 个隔离 Host 场景通过**，包括前台记忆、内部守卫和 Desktop Host IPC。夹具库中探索入口和长期 run 表为空，确认既有宿主没有启动新路径。 [Host 回归](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/tests/verify-native.mjs)
- Python 对 Core 和测试目录所有 `.py` 执行 `compile`。Node 执行 `node --experimental-strip-types --check companion/tests/native-fixture.mts` 与 `node --check companion/tests/verify-native.mjs`。`git diff --check` 与 `git diff --cached --check` 通过，弃用 DSH Session 历史 API 扫描零命中。环境为 Windows、DSH Desktop 0.2.1-rc.3、Python 3.14.5、SQLite 3.50.4 与 Node 22.14.0。

### 回滚与验证边界

隔离工作树保留由实际 v7 基线生成的合成库 `companion/.state/phase4-v7-baseline.sqlite3`，SHA-256 为 `310db52b22c67e915f80c55605dce7074ea5f964fc16a0fd65beaad36104353b`。副本实际升级至 v8，旧回执可查询、冻结证据可随原 ready 计划继续结算，SQLite 完整性及外键检查通过。回滚先停止隔离 Host，再切回 Phase 3 Patch 1 并使用 v7 备份的副本，v8 库另存供核验。

长期回顾由受信合成宿主终局驱动。真实 DSH 独立 Session、模型入模和裁剪、终局/取消/flush 映射、后台调度和结果投递留待 Phase 5 验证。Electron 窗口和 QQ 本轮未实测。等待独立复审。

---

## REFACTOR-008 · Phase 5 方案审查

Task ID: REFACTOR-008 · Phase 5 Task 0  
Status: REVIEWED · AWAITING DECISIONS AND IMPLEMENTATION AUTHORIZATION

**建议按下列条件批准分段实施。** Phase 4 的固定批次、暂存、CAS 和 Core 结算可以复用。上线前需要证明两条宿主边界。第一，内部 Session 的原话、工具结果和输入入口对普通会话通路隔离。第二，完整材料到达经核验的模型请求边界后，Host 才能确认交付。两项都应先用真实 DSH 生命周期和确定性模型夹具验证；实际所选模型配置及供应方请求路径另行验收。

审查基于 Phase 4 代码 `d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c`。核验时 `refactor-008-phase4` 与 `refactor-008-phase5` 均指向该提交。本机 DSH Desktop 和 ASAR 核心包均为 0.2.1-rc.3，并对照该版本上游源码与 Companion 已有隔离用例。此次是静态审查，未运行用例、迁移、模型或 QQ。 [现有 DSH 回归](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/tests/verify-native.mjs#L274) · [DSH 0.2.1-rc.3 发布提交](https://github.com/deepseek-ai/deepseek-harness/commit/1f81c047fc48fa190a683e469daa699857e9afe8)

### 1. Review 原生 Session 与工具接缝

**可行，须区分工具展示、执行权限与 Session 访问。** 现有 `runInternal` 已用 `agents.withoutInitiator`、`agents.create`、`followup`、`whenIdle` 运行独立 Session。现有 `agent/created` 对内部前缀直接全禁工具。DSH 的 guard 只能追加拒绝，后续 guard 无法放开。建议保留旧内部执行分支的全禁规则，为有私有 Host 租约且已完成初始化的认知 Session 使用单独分支。用原生 `agents.create({ setup })` 在发布前完成作用域、闸门和 System Prompt 安装，配置失败即终止创建。 [当前 Adapter](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/index.mts#L75) · [当前 runInternal](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/index.mts#L206) · [原生创建 setup](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent/src/index.ts#L100) · [单调 guard](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1134)

工具采用**仅认知 Agent 作用域注册**，Host 从 `review.describe(context)` 取 schema，再与本地明确的允许清单取交集。用 `agent.ctx.tools.presentAs('native')` 及 `restrict({allow: []})` 屏蔽继承工具，再让 scope guard 和每个执行闭包校验实际 Agent 对象、Session、当前尝试、匹配的原生 turn、已登记工具与存活信号。现有 registry 的限制针对继承工具，同 scope 工具和 PTC 的 `run_code` 有独立入口。验收要比对实际发出的工具 schema，并检查 scope 新增工具仍被拒绝。写入、确认及有前后依赖的材料调用按原生 exclusive 执行，不能靠并行请求抵达 Core 的顺序。外部能力、普通 owner 即时写及其他插件统一拒绝。 [原生工具展示](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L985) · [继承过滤规则](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1098) · [作用域工具与 PTC](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1209) · [原生工具串行契约](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1311)

| 模型可见能力 | 受信路由 |
| --- | --- |
| 批次页和完整原话 | 批次预览调用 `review.page`。完整原话包装为 `review.material` 分片，Host 验证交付后才调用 `review.acknowledge`。可另给带相同 fence 的邻域 ID 枚举。 |
| 历史和认知读取 | `original_search`、`memory_search/read`、`role_read`、`pin_read`、`entry_list/read` 走 `review.tool`。证据区间走 `review.evidence_view`。 |
| 认知和入口写入 | 现有 memory、role、pin、entry 写工具走 `review.tool` 暂存。Host 用已验证的执行身份和原生 callId 构造私有信封。 |
| 完成或暂缓 | 模型可表达 `confirm` 的计划完成意图或 `defer`。Host 驱动可信终局。模型工具参数不含 owner、session、run、终局、时间戳或交付确认。 |

方案中的 `original_read` 是模型需要的能力名。当前前台工具走 `Memory.read`，该函数不执行 Review fence。现有 `review.describe/tool` 也没有暴露前台的读原话入口。最小实现是以 `material/evidence_view` 封装独立执行的读原话能力，保持完整分片和可信确认；若需连续窗口，范围查询同样使用该快照。 [前台部分原话 API](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/domains.py#L233) · [认知工具清单](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L16) · [完整材料与证据](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L70)

**普通会话可访问性需要先做专门验证。** `withoutInitiator` 只清除发起者归属，Session 前缀也只被当前 Companion 识别。DSH 的 list/search 有 remoteAccess 筛选，而 owner 在当前上游策略中默认允许，普通 prompt 也按 Session 取 Agent。因此使用共享会话目录时不能推定内部结果不可见。首选验证宿主能对持久登记的认知 Session 同时限制 list/search、page/follow、prompt/steer、fork、恢复与外部转发，并回归自带 Desktop IPC。测试需覆盖冷恢复和继承。若同一部署缺少完整拦截点，最小替代是隔离的原生 DSH Host 组合及 Session 存储，保留同一个受信 Core，认知 Host 不挂通用会话/QQ 路由。在隔离边界通过前只使用合成夹具。 [普通会话读取](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/api/session-controller/src/index.ts#L275) · [普通会话提交](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/api/session-controller/src/commands.ts#L319) · [owner 访问基线](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/api/remote-access/src/index.ts#L194) · [旧内部输出与工具守卫夹具](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/tests/verify-native.mjs#L274)

### 2. 开放小本本快照与完整交付

**可做执行时快照，完整交付与上下文额度需单独验收。** `entry_list` 当前返回预览并按每页已提交状态筛选，`entry_read` 只读当前内容，入口没有历史版本正文。因此在 `review.start` 的事务中冻结当时全部 open 条目的有序 ID/version/content，按 attempt 保存，重复同 run 读取相同快照。重试新 attempt 重新冻结入口，此时 Phase 3 批次及原话 fence 仍复用。建议私有 `review.bootstrap(context, cursor)` 返回带总量、位置、digest、明确续页和末页的 manifest。Host 启动时主动提供正文，分页由 Host 主动推进，`entry_list` 仍供模型查现在的条目。 [当前入口列表与读取](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/entries.py#L61) · [批次尝试建立](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/review.py#L70)

优先把全部条目放进容量允许的首个请求。超预算时先在同一 Review Session 走分片初始化，允许读取控制信息，Host 逐页确认实际请求边界，再放开批次正文、认知写入和 confirm。合成上下文包含明显的资料边界，入口正文只作为数据。记录已交付的顺序和摘要，恢复按原快照重放。入口注入不会生成 `entry_mark_reviewed` 的当前版本阅读凭据，仍须单独完整 `entry_read`、显式暂存与成功结算。入口在尝试期间被编辑时，编辑以看见的版本提交 CAS，旧版本冲突时重新读取。最小复用方案保留现有实时 `entry_read` 产生审视凭据，注入页无此凭据。 [入口 CAS 与读取凭据](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/entries.py#L84) · [暂存凭据校验](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L175)

有限上下文与“所有入口必须在同一个请求里完整可见”无法同时无限扩展。建议主人认可**同一会话分片完整交付、交付完毕后才开放分析材料**，并明确模型端不能证明是否逐条理解。若要求同时可见且预算不足，标记此次无法完整交付并暂缓。严禁用截断、系统自动摘要或只给可选入口来替代完整原文。 [DSH 请求派生](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L676)

### 3. global pin 一次性注入及人格画像

**可行，需持久化快照与注入恢复。** 当前 `Cognition.open_session` 的 `session_snapshot` 同时被 `active_session` 用作前台资格，且拒绝已登记的内部执行 Session。建议复用一个内部事务函数来查角色 ID/revision 与 active global pin 当时的 binding version、node revision。前台仍由 `session.open` 授权，内部只在可信认知 start/lease 中建立上下文，保存至独立会话快照表。角色内容按固定 revision 注入 System Prompt。global 索引正文由 Host 序列化为一次性合成 User Message，经现有 `agent/pre-step` 入场路径，在第一条可信实际请求前加入，使用独立来源 `companion-session-context`。DSH 对 `runtime-context` 有特殊替换行为，建议使用自有来源。冻结条目只按 revision 取正文，材料引用仍由原话工具控制。 [角色快照与前台资格](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/cognition.py#L91) · [现有合成消息](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/index.mts#L114) · [原生消息入场](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L422)

先在 Core 写入待注入快照、唯一注入键和确定性正文摘要，再生成 DSH 消息。原生 `createUserMessage` 每次生成新 ID，恢复去重依据持久来源标记中的会话注入键及摘要，消息 ID 可作为回执附加字段。确认实际 Session 的 child-owned `user/message` 已追加，调用 native flush，然后记录持久 seq 和状态。崩溃恢复用 `sessionPersistence.open(id,'read')` 分页核对自己的原生事件；发现匹配事件只补记回执，确认没有该事件且有完整日志依据时才补投。未知、错误摘要或重复匹配要停止重放等待核对。合成来源继续由 `dialogue` 排除，内部 Session 整体不挂前台捕获。空绑定及已有历史的旧 Session 应记为无需补投或 legacy，避免升级后把今天的绑定当成历史快照。 [消息 ID 生成](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/llm/llm/src/message.ts#L221) · [持久重放分页](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/dialogue.mts#L172) · [原话来源过滤](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/dialogue.mts#L19)

另需验证两个边界。DSH fork 会继承原生前缀，父 Session 的合成 pin 可能进入子会话模型请求。仅靠 child-owned 去重无法过滤继承内容。先验证可否在受支持的出站投影按来源和原 Session 排除父注入，再为子会话送自己的快照；若无法隔离，由主人明确 fork 的继承预期。顺序执行允许，租约只约束在途。默认给每个认知执行新建 Session，使“角色按 Session 固定”与“用新执行时背景”同时成立。显式复用时需保证角色快照符合需要，并验证上一 run 的材料、证据或工具权限没有越过本 run 边界。 [原生派生消息与压缩](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L970) · [Session 恢复与 fork 修复](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/repair.ts#L203)

### 4. 完整执行时序、交付证据与终局

1. **准备与占用。** Host 在可信入口通过 `candidate/prepare` 复用或创建批次，申请 Session 的活动租约，再在同一 Core 写事务绑定 attempt、角色/pin 和开放入口快照。记录预期原生任务消息 ID 及启动位置。跨 Review/Exploration 同 Session 只允许一个持有者，Core 起机恢复从持久运行记录重建；Host 只对真正持有且匹配的对象放权。结束时等待取消或完成、drain/dispose 后释放。Phase 4 的同批唯一索引覆盖批次，当前缺同 Session 跨类型的持久活动约束。 [既有开始边界](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/review.py#L70) · [既有 Exploration 运行身份](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/exploration.py#L25)
2. **装配与提交输入。** 以 scoped setup 绑定可信路由，先安装事件监听，再发布认知 Agent。用已登记的原生合成任务消息和 notebook/global pin manifest 启动。以匹配 Session、自己 seq 和任务消息 ID 的 `turn/start`、原生 `user/message` 入场确认拥有该 turn，超预算时先按独立的初始化 turn 逐页交付，登记各自消息 ID，只有之后明确定址的分析 turn 可以触发结算。额外的非预期用户/steer/followup 输入中止尝试。并行前台 Session 继续捕获，固定批次快照不移动。 [现有入场观察](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/index.mts#L219) · [原生 turn 开关](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L295)
3. **交付与确认。** DSH 会记录 `tool/result`，也会从可投影、可压缩的 surface 重新派生 request messages。工具执行成功或事件落盘都不能单独作交付证明。建议 5.1 在实际 provider dispatch 前的已选路由记录可匹配的请求消息/片段摘要，核对分片在本次调用完整存在且对应模型调用已进入正常路径后再签发 Core ACK。在确定性 adapter 上检查实际 `request.messages`，真实选用的供应方要再覆盖 adapter 后续编码或裁剪。上游 `agent/request` 只提案请求配置，不能靠它读取最终消息。未找到通用的供应方送达回执；如该路由无可验证接缝，只能报告有效入模未证明并阻止生产结算。模型自报、回显投递 token、工具结果出现这三者都不能代替该核对。 [工具结果持久记录](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/tool-calls.ts#L269) · [配置 waterfall](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L564) · [最终消息派生](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L676) · [LLM 派发边界](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/llm/llm/src/index.ts#L956)
4. **可信最终结算。** `confirm` 只冻结计划。等同一原生 turn 正常 `turn/end`、`whenIdle`、在途调用排空、无取消，核验 flush 返回 true。DSH 可在无输入或工具结束语义下出现 completed，也会把工具失败物化为结果，因此 Host 必须核对实际模型请求、错误锁存、Core ready 及同一执行输入。首个验收采用严格模式，非预期工具拒绝和异常使尝试失败。建议在已验证穷尽覆盖的确认之后留一次正常收尾，由 Host 与 Core 按顺序完成结算。SQLite 中持久化可重放的已验终局意图（绑定原生 turn、起止 seq、消息身份、校验摘要），在确认 `ctx.sessions.flush` 成功并可读取相应持久事件以后记录。再用稳定 terminal_id 调 `review.finish(succeeded)`。取消先写入可信状态，并与成功结算由 Core 原子定胜负。 [whenIdle 与错误收敛](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L237) · [completed 的分支](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L319) · [flush 的布尔与失败语义](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L1308) · [Core 确认、终局与幂等](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L204)
5. **冷恢复。** 先查 Core 是否已有成功/失败回执。没有回执时，以原生只读 `read(offset,len)` 校验握手标记、own seq 与匹配的终局，只有持久的 Host 已验意图与原生日志一致且没有已受理取消时重放同一终局。只有普通 `turn/end`、无 matched 入场、残缺日志、未知 flush 结果或冲突身份均采用 `abandoned`；原批次由新 attempt 重试，游标保持。DSH 会给开口日志补 `interrupted`/ `forked` 闭合，这类事件不符合成功资格。生产终局意图存 Core；上游 `appendPluginRecord` 明文限制实验包、迁移只尽力保留，不建议把它当必需的业务回执。 [读取持久 Session](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/session/session-persistence-jsonl/src/index.ts#L388) · [原生补闭合](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/repair.ts#L203) · [实验记录约束](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L468) · [Core 按已知身份读取/结算](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L215)

### 5. 自主触发与频率

**可复用捕获完成钩子作为提醒机会。** 当前 `dialogue` 在可信 Owner turn 结束后先 reconcile/flush，现有回调随后调用 `host.dialogue_completed`。Phase 5 可利用此接缝计算 `review.candidate`，在下一次合格 Owner turn 给出简短候选状态，或注册专用声明式前台工具供模型查询。模型显式选 start 或 defer，Host 只接受受信 Owner 调用，然后脱离前台 turn 的生命周期后台驱动。候选建议报告状态和有界积压数。v8 接口只有状态、cursor 及可选批次，必要时补最小数量、近期终局元数据的只读投影。接单先去重，prepare 再定有界前缀。失败重试遵守同一固定批次及退避，`empty` 时的开放入口不触发执行。现有 Activity 的 followup 及内存 pending 不做可靠调度。 [捕获后机会](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/dialogue.mts#L212) · [当前接线](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/adapter/index.mts#L64) · [candidate 与 prepare](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/review.py#L33)

建议默认后台提醒关闭，可信手动触发和暂停/恢复可用。若主人开启提醒，可先试 **至少 8 条未整理原话且两次提醒间隔至少 30 分钟**，失败重试同样受冷却约束；待结算批次优先可手工重试。数量只是减少打扰的预算，是否申请由模型决定，手动触发可省略冷却但仍需通过权限、空范围和活动租约检查。暂停默认停止新启动，取消在途另设明确动作。需要跨重启保存 pause 及最近提醒时间，避免重启时反复提示。没有固定每日/每周任务，长期 Exploration 只接受明确私有请求。

### 6. DAG 的使用规范

**只改说明，沿用 DAG 校验与结构。** 建议共用一段指导覆盖前台 `GUIDANCE`、私有 `describe`、`memory_link/reconnect` 和 README。建议文字为「parent → child 表示从 parent 沿一个有意义的认知脉络值得继续读的下层理解。child 可以是具体例子、组成、表现或展开，并可有多个 parent。相似、同属大话题或猜测有关不足以连边。已有清楚的共同上层理解时可建上层节点；待验证的联系写进入口。独立可检索的不确定观察可入 DAG，注明证据和不确定性，同时考虑是否值得留一个未来观察方向。避免同步复制正文，优先修订现有索引和入口。」无需增加 edge type、Node 状态或语义评分。 [前台描述](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/main.py#L43) · [连边、重连工具说明](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/main.py#L138) · [私有工具说明](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/planned_execution.py#L194)

### 7. 建议 v9 的最小持久结构

| 结构 | 最小职责 |
| --- | --- |
| `managed_session_context` | Session ID 与用途。保存人格/画像冻结引用和 pin 注入键、摘要、状态、已持久事件 seq。前台旧角色快照可复用已有引用。该表本身不授予前台资格。 |
| `session_global_pin` | 每个 Session 的稳定序及 binding ID/version、node ID/revision。引用已有历史，按需取正文。 |
| `cognitive_host_run` | 使用现有 attempt/run 记录的主键及 Session ID，记录活动租约状态、原生任务消息与 turn/seq、终局验收标记/摘要及取消状态。对活动含清理期的 Session 设部分唯一约束。Host 通过可信读取枚举未完成绑定，业务回执继续归入原 Core 表。 |
| `review_open_entry` | attempt、位置、entry ID/version、冻结内容。清单和顺序 ACK 可附于对应 Host run；只存完成验证所需元数据。 |

两类上下文资格需在同一短写事务内建立。v8→v9 以新增表和索引为主，保持 v8 业务回执、Stage、原话、图和角色数据原值；旧前台 Session 的身份照原表检查。新库与 v3–v8 迁移链同测，老库旧活动尝试保留原状态，无法定位可信 Host 后由显式废弃流程处理。测试升级失败回滚、真正 v8 数据迁移和权限校验。回滚先停止隔离宿主，恢复迁移前 v8 数据库副本及对应程序；DSH 日志单独留存且与同一备份时点对齐，v9 已提交变化不通过降版程序强行搬回。 [当前 v8 表与事务开启](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/store.py#L130) · [当前迁移链](https://github.com/meijn572/dsh-qqbot/blob/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c/companion/core/store.py#L235)

### 8. 实施拆分与放行标准

| 阶段及依赖 | 最小交付与验收 |
| --- | --- |
| **5.1 原生能力探针，独立起步** | 用真实 DSH Host + 确定性 adapter，从私有会话启动到 scoped gate、实际 schema 核对、完整工具结果经过模型请求、匹配 turn/end、flush 和 cold log。验证普通会话不能列出、读取、驱动或接收内部输出，测试故障时失败关闭。重点测工具报错但 turn completed、分片裁剪、Web/Desktop IPC 与并发前台。这是最大风险项，也可先用一条合成原话走完 `prepare→ACK→confirm→finish` 零修改固定批次，生产开关仍关闭。 |
| **5.2 v9 和可靠上下文，依赖 5.1 接缝** | 事务迁移、活动租约、内部角色、Notebook 快照与 global pin 注入。验证跨重启去重、同 Session 并发拒绝/终局后释放、并发入口修改 CAS、旧会话与 fork、长入口完整多页。测试每个崩溃边界及原话/证据过滤。 |
| **5.3 真正的 Review 结算链，依赖 5.1、5.2** | 受限原生 Review 全工具及 Host 终局。验收固定范围、漏页拒绝、入口加 DAG 混合提交和冲突回滚、旧/错 run、重复终局、前台继续聊天、恢复再试、持久回执和无外发。之后才按明确授权验证实际选用模型的入模与语义。 |
| **5.4 主人控制与提醒，依赖 5.3** | 可信手动调用、pause/resume、可配置提醒及冷却，验证失败和空范围不连环启动、仅后台执行有新材料的 Review。显式 Exploration 复用初始化时可单独验收，归入按需能力。 |

待主人决定三件事。第一，是否认可开放入口完整多页初始化，以及超过上下文上限时的处置。对于 global 索引总量无法放进一条上下文消息，也需确认前台继续对话并明确记录注入未完成，或暂缓该 Session 初始化。第二，是否要求内部 Session 对主人自己的普通会话目录也不可见；建议以默认隔离为目标，若共享 Host 接缝不足，确认采用私有原生 Host 组合。第三，确认是否启用建议提醒门槛和冷却，或先只手动运行。进入实施前由 Chat 和主人确认，停在方案审查。

---

## REFACTOR-008 · Phase 5.1 主会话原生探针

Task ID: REFACTOR-008 · Phase 5.1  
Status: ISOLATED PROBE COMPLETE · PRODUCTION BLOCKED

### 结论与交付

同一个真实 DSH Session 可以运行普通对话 A、受信整理 R、后续普通对话 B。使用确定性 adapter 和受限测试 preset 时，R 的实际请求保留了 A 的原生对话，固定批次可以完成零修改结算或带一项暂存写入结算。默认 DSH preset 的工具可见面、下一轮真实输入的原生认领时点，仍是生产接入的阻塞项。两项均有实际探针记录。 [探针](https://github.com/meijn572/dsh-qqbot/blob/a29c0dd582adf666ed408974b7a26e1c47463287/companion/tests/review-probe.mts)

基线 `d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c`，交付分支 `refactor-008-phase5`，提交 `a29c0dd582adf666ed408974b7a26e1c47463287`。改动为 `core/review.py`、`scripts/host.mjs`、`tests/{inspect_db.py,native-fixture.mts,review-probe.mts,verify-native.mjs}`。Core 在私有 `review.start` 接口新增显式 `foreground` 模式，要求已登记的普通 Session，保持默认隔离入口、排他批次和独立 Exploration 边界。启动脚本仅在确定性夹具选项启用探针。夹具使用同一个 DSH Host 与同一隔离 SQLite 库，借额外私有 Core 连接等待前台捕获的持久投影。没有 v9 迁移及生产 Review 注册。 已核对远程分支指向本次提交。受限 preset 是测试条件，贡献的插件与默认 preset 有区别。 [基线对比](https://github.com/meijn572/dsh-qqbot/compare/d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c...a29c0dd582adf666ed408974b7a26e1c47463287)

### 原生顺序与权限

- 使用受信夹具工具模拟 A 内的模型选择，原生 `agent/turn-stopping` 通过 `agent.inbox.prepend('next-turn', …)` 预约 R。首个 pre-step 校验 A 的 completed 及捕获投影已越过其原生终局 seq，然后执行 candidate、prepare、start。用实际 Session 对象、消息 ID、own seq、turn 及私有 run/attempt 绑定；错误 run 被 Core 拒绝。观察到 A 为 turn 1、R 为 turn 2、排队后的 B 为 turns 3/4，模型请求未混入这些普通提示。另一个独立普通 Session 能在 R 结束前完成对话。 [原生首步认领](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/inbox.ts#L102) · [原生 turn 边界](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L295) · [测试断言](https://github.com/meijn572/dsh-qqbot/blob/a29c0dd582adf666ed408974b7a26e1c47463287/companion/tests/verify-native.mjs)
- **原生 claim 提前。** Web 与 Desktop 零修改均观测到 `claimBeforeSettlement=true`。DSH 在 R 的 `turn/end` 后先发起下一 `turn/start` 并认领下一条，再进入可等待的 pre-step。探针保证 B 的普通模型请求与工具执行在 R 的 flush/结算之后，认领事件本身更早。因此只证明模型处理顺序，严格的「R 结算后才原生认领 B」未成立。取消 R 后用 `keepInbox` 的原生取消路径，必要时让原生 `send` 唤醒保留队列，合成唤醒在 pre-step 剥离。固定使用原生 `mode=queue`。原生 `steer` 可送入 next-step，且 pre-step 已发生 claim。实际转向或改队列仍需在认领前由宿主明确限制或原生重定向，探针拒绝混入，未证实此类输入无损续处理。 [原生 claim 在 pre-step 之前](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L267)
- **默认 preset 的 R 工具展示未通过。** 即使 `presentAs('native')`、`restrict({allow: []})`，真实请求仍带 Agent 自己注册的 `subagent` schema。该场景发现额外工具就停止材料 ACK 和结算。受限测试 preset 的真实请求恰好包含 `review_probe_page/material/confirm/defer` 与由 scope 覆盖的 `memory_create`，并由执行层检查实际 Agent、Session、入场和 run。外部与无关工具、当前作用域之外的工具被拒绝，前台 B 的 `memory_create` 恢复即时写入。默认 preset 中额外 `subagent` 的实际调用未触发。 [继承过滤及 Agent 自有工具](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/src/index.ts#L1098) · [subagent 自有注册](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/tool-subagent/src/index.ts#L341)

### 材料、终局与输出

- 以真实冻结成员页取 ID，长 A 分两片，A 的助手回复一片。Core 返回的材料只有在确定性 adapter 看到对应原生 callId 的完整 `request.messages` 内容、SHA-256 一致后才 ACK。下一片在前一片确认后才发起。模拟修改返回正文可以得到原生工具结果，但摘要不符，Core 覆盖未达成。有可信 Core ready、实际匹配的 `turn/end completed`、无锁存异常/取消、成功的 `ctx.sessions.flush` 和该 seq 的持久记录回读时，才发送带稳定终局键的 `review.finish`，相同终局可重放。首个探针将任何执行错误作为失败，尚未区分可恢复参数错误。 [原生请求构造](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L676) · [原生 flush](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/session/src/index.ts#L1308) · [探针结算](https://github.com/meijn572/dsh-qqbot/blob/a29c0dd582adf666ed408974b7a26e1c47463287/companion/tests/review-probe.mts)
- Web 与 Desktop Host IPC 的 `session/page` 都可见 R 的原生内部文本。实际 SQLite 原话没有这些文本，也没有合成整理提示。B 的消息 ID 各保存一次。夹具根据可信的真实用户 turn 生成的模拟普通输出不含 R 的文本。真实 Electron 窗口、QQ 及其他外部投递路径未运行。主 Session 的原生上下文不做全量冻结，本批冻结的是摄取前缀与受约束的交付。生产模型服务的编码、裁剪、传输及真实理解仍待验证。 [旧捕获规则](https://github.com/meijn572/dsh-qqbot/blob/a29c0dd582adf666ed408974b7a26e1c47463287/companion/adapter/dialogue.mts#L94)

### 验收与后续拆分

- `python -B companion/tests/core_test.py -v`，**34 项通过**。旧 review/exploration 权限与跨版本行为均回归。
- `node companion/tests/verify-native.mjs` 的现有 **6 个隔离 Host 场景通过**，包含旧 generic internal 全禁工具与 Desktop 附件/输出隔离。用 `COMPANION_TEST_REVIEW_PROBE=only` 运行 Web 探针，**9 个场景达到预期**。零修改和一项暂存写入各结算 2 个成员，缺片、取消、未确认、工具异常、单次 Review flush 故障、默认 preset 白名单失配及主动暂缓均停在原游标。成功组核对实际原话、交付、游标和待写可见性。取消时未提交的写入在正常 B 恢复前丢弃。
- `COMPANION_TEST_REVIEW_PROBE=only`、`COMPANION_TEST_REVIEW_CASES=zero`、`COMPANION_TEST_REVIEW_DESKTOP=1` 运行同一脚本，**Desktop Host IPC 零修改通过**。两种 Host 均以 `D:/ds_harness` 和 `D:/python/python.exe` 为测试路径。DSH 0.2.1-rc.3、Node 22.14.0、Python 3.14.5、SQLite 3.50.4。Python/Node 语法、Git diff 检查及弃用 Session API 扫描通过。故障针对单次 Review flush，未覆盖共享存储持续故障。原生超时注入、崩溃后可信终局重建、插入位置极限竞态和真实转向无损归队未验证。 [回归与探针脚本](https://github.com/meijn572/dsh-qqbot/blob/a29c0dd582adf666ed408974b7a26e1c47463287/companion/tests/verify-native.mjs)

建议下一步先解决两个原生接缝。一是给现有 Agent 增加按 turn 生效的完整工具过滤，应覆盖 Agent 自有工具在实际 request 和执行两侧的能力。二是若产品坚持结算后才允许 native claim，应使用可等待的原生 between-turn 边界或等价原生队列控制，同时保证活动 R 期间 steer 入口转为普通 queue。确认接缝后再做持久的宿主终局、Notebook 和 global pin 上下文，最后接主人启动与提醒。生产路径保留关闭状态，等待独立审查。

## REFACTOR-008 · Phase 5.2 交付

2026-12-12（北京时间）

**隔离实现已验证，待 Chat 与主人审查。** 代码仅发布到 `refactor-008-phase5`，基线 `a29c0dd582adf666ed408974b7a26e1c47463287`，发布提交 [`bb1a640`](https://github.com/meijn572/dsh-qqbot/commit/bb1a640cb0d65773450e19f5824805be26ce27fd)。`enableNativeReview` 默认关闭。生产服务、数据和自动提醒节奏均未启用或迁移。Git HTTPS 连接被重置，远程提交经 GitHub Git 对象接口发布，与隔离工作区提交 `12a9989` 的文件树完全一致。

### 实现

- 现有 Companion Adapter 通过普通可信回合的 `review_choose` 开始或暂缓。它使用同一原生 Session 的 `turn-stopping` 预约 R，并在 `pre-step` 等待 R 结算后才让 B 入模。普通记忆工具即时写入。R 使用同名工具，通过实际 agent、turn、原生 `tool/call` 和 Core run 路由到暂存事务。默认 preset 可展示子代理和发送工具，隔离测试中实际调用均被拒绝。普通内部执行和非可信 owner 仍走既有守卫。
- 固定批次保留原快照边界和重试范围。`original_read` 在 R 使用分片交付，`review_evidence` 生成受快照约束的证据视图。Adapter 在 DSH `llm/stream` 中核对实际请求的交付 ID 和内容摘要，收到有效流后才发 ACK。已在对话里的原话这轮仍走统一分片验证。确认只锁定计划，原生 completed、flush、持久事件身份、覆盖和 CAS 均通过后，Core 原子应用计划和更新 cursor。
- v8 → v9 增加 `native_review`、`session_pin_context`、`session_pin_item` 三张表。记录 Review 原生 prompt、turn、起止事件与终局，以及 global pin 版本引用和原生注入回执。已知成功终局在重启时复核原生记录后幂等重放，未知终局废弃并保留待重试批次。丢失 finish 响应时先查既成回执。若无法确认，禁用新的 Review，撤销旧 run 的执行权限并记录错误。
- 小本本在 R 开始时按创建顺序注入 open 条目的完整内容、ID、version。12,000 字符预算外的尾部有显式遗漏数量，用 `entry_list` 和 `entry_read` 分批查看。注入不计审视。隔离夹具在首轮新建潜在线索，下一轮收到旧入口后关闭。普通和整理回合共用 DAG 连边指导，parent→child 表示有意义的下级阅读入口。
- 新会话冻结人格和画像已固定的 revision，并以单条合成 User Context 注入 active global pin 的 binding/version 和 node/revision 对应索引。普通回合后续复用同一条历史消息，索引和合成 Review 内容均不进原话库。旧 v8 会话不补造历史快照。已验证同会话索引更新后仍读旧版本，新会话读取新版，以及原生注入已持久、Core 回执丢失后的去重。

### 验证

使用本机 DSH 0.2.1-rc.3、Node 22.14.0、Python 3.14.5、SQLite 3.50.4、确定性模型与隔离数据库。

| 范围 | 通过 | 覆盖 |
| --- | ---: | --- |
| Core | 38 | 既有 34，加原生终局重放、pin 冻结、Notebook 超预算与实际 v8 库备份/迁移/DDL 回滚。旧版 Core 重新打开恢复的 v8 副本，ready 计划仍在。 |
| 既有 Host | 6 | 原话与恢复、角色快照、DAG、fork、非可信 profile、Desktop 附件与旧 internal 守卫。非可信 profile 同时实测了 Review 启动工具。 |
| Phase 5.1 等价回归 | 9 | 保留 8 个旧场景。stock 场景改走正式 Adapter，验证子代理 schema 可见、执行被拒绝，以及越界原话和发送调用被拒绝。 |
| Phase 5.2 Web | 11 | 9 个 Review 场景，加 pin 恢复/继承和 Review 冷重启。 |
| Phase 5.2 Desktop Host IPC | 9 | 与 Web 共用 9 个 Review 场景，经真实 Desktop Host 子进程的本地 RPC 接缝。 |

两种 Host 的 9 个 Review 场景为写入、零操作、缺片、未确认、取消、超时、flush 失败、暂缓、Core 成功回执丢失。首次成功批次 2 个成员、长原话共 3 个 ACK，cursor 从 0 到 2。非成功终局 cursor 保持 0。正常 B 看得到已提交的 R 写入，并可即时写入。普通输出记录只选择实际入场的真实用户回合。核对了 R 输出在原生 `session/page` 中可查，且没有进入夹具的普通输出记录。另一个 Session 在 R 结算前完成普通对话。冷重启通过隔离库重设为回执前状态复现已知终局和未知终局两个窗口。

```powershell
$env:COMPANION_TEST_V8_CORE = '<Phase 4 独立检出>/companion/core/main.py'
python -B companion/tests/core_test.py -v

$env:COMPANION_TEST_REVIEW_PROBE = '1'
node companion/tests/verify-native.mjs
Remove-Item Env:COMPANION_TEST_REVIEW_PROBE

$env:COMPANION_TEST_NATIVE_REVIEW = 'only'
node companion/tests/verify-native.mjs
$env:COMPANION_TEST_REVIEW_DESKTOP = '1'
node companion/tests/verify-native.mjs
```

### 接缝限制与后续验收

- **steer 暂不放行。** 已验证普通公开 `session/prompt(mode=steer)` 在活动 R 的补排，保留 RPC 身份，未进入 R 请求，在后续独立 turn 处理且只采集一次。DSH 先认领 next-step，Adapter 在 pre-step 补排，跨越这两步的硬崩溃或紧邻取消仍未证明能恢复原队列。也未验证带附件 steer、队列编辑等其他入口。取消或超时后，测试实现用一次合成唤醒让原生 driver 继续已有队列。建议在放行前验证原生入口能在认领前改为 next-turn，并覆盖取消竞态。[DSH 原生 inbox 实现](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/inbox.ts)
- **fork 沿用原生继承。** 已验证父历史含 pin 消息时子会话沿用原消息，即使当前绑定已有新版，子会话也不会叠加另一份。fork 早于注入点、其他 seeded 入口及 compaction 后持有何种 pin 内容尚待验证。需要先确定原生投影行为，再决定何时补注。
- 缺片覆盖使用确定性夹具。真实供应商对最终消息的编码、裁剪和入模，实际模型能否从小本本发现规律，Electron 界面、QQ 投递、其他插件的外发路径和常规自主调度均留待单独验收。持续 Core 或持久化不可用会停用 Review，普通对话仍依赖所需的原生存储和 Core 调用，本轮只验证了可恢复的单次故障。

## REFACTOR-008 · Phase 5.3 专属试用环境

2026-12-12（北京时间）

**专属试用入口已交付。** 基线 `bb1a640`，试用代码提交 [`87e1aab`](https://github.com/meijn572/dsh-qqbot/commit/87e1aab86318f0a9c9cf162edb7091a943c995de)，分支 `refactor-008-phase5`。使用现有 Adapter、Core、SQLite v9 和启动器。真实配置验证到本机 Web 和模型设置。聊天、整理与恢复流程使用确定性模型验收，真实模型由主人主动试用。

### 主人直接启动

下面用独立 checkout 和新的试用目录。已检出试用分支时，从该 checkout 根目录开始。修改实际安装路径和示例人格。

```powershell
$code = Join-Path $env:LOCALAPPDATA 'CompanionTrialCode'
git clone --single-branch --branch refactor-008-phase5 https://github.com/meijn572/dsh-qqbot.git $code
Set-Location $code
$install = 'D:\ds_harness'
$python = 'D:\python\python.exe'
$trialRoot = Join-Path $env:LOCALAPPDATA 'CompanionTrial'
$state = Join-Path $trialRoot 'trial-01'
$personaFile = Join-Path $trialRoot 'persona.txt'
New-Item -ItemType Directory -Force -Path $trialRoot | Out-Null
'请用中文陪我聊天，语气自然。' | Set-Content -LiteralPath $personaFile -Encoding UTF8
node companion/scripts/host.mjs --trial --install "$install" --python "$python" --data-dir "$state" --persona-file "$personaFile" --review-timeout 300
```

- 浏览器打开原生 DSH。终端的 `dsh web:` 行也会给出完整入口，绑定 `127.0.0.1` 的临时端口。加 `--no-open` 只打印地址。首次入口含本地登录信息，留在本机。
- 在「设置 → 模型」为试用 profile 登录 DeepSeek 或配置受支持的模型路由和本地密钥，再用聊天输入框的模型菜单选择。原有凭据不会继承，必须在试用环境自行配置。支持的模型可在菜单切换思考强度或在模型配置中设置上下文窗口和最大输出 token。可加 `--initial-profile-file <UTF-8 文件>` 初始化画像，默认空。
- 先聊几轮可核对的经历，再输入「请整理一下近期经历」。模型通过 `review_choose` 决定开始或暂缓。同会话会出现独立整理回合。建议先观察一轮原话、证据、DAG 与小本本变化，再用新经历检验是否复用索引或修订旧入口。整理超时默认 300 秒，可设 30–1800 秒。自动批次和长期回顾关闭，失败批次可由主人再次请求。
- 在启动终端按 Ctrl+C 关闭。重新进入同一 checkout，设置相同的 `$install`、`$python`、`$state`，执行下列第一条命令继续。第二次独立实验改用新的空数据目录并提供初始人格。人格文件只用于初次写入，重启沿用角色修订。

```powershell
node companion/scripts/host.mjs --trial --install "$install" --python "$python" --data-dir "$state" --review-timeout 300

& $python -B companion/tests/inspect_db.py (Join-Path $state 'companion.sqlite3') --summary
& $python -B companion/tests/inspect_db.py (Join-Path $state 'companion.sqlite3')
```

`--summary` 显示原话计数、最新角色、开放/关闭入口、cursor 和最近 Review。用 Session 与 turn 核对实际 R。`active` 可看到暂存数，`ready` 表示计划已确认，`completed` 与 receipt 表示实际提交。失败等终态单独显示。完整视图可查看原话、节点、修订、连边、证据、绑定和冻结引用。两条命令均只读。[Companion 试用说明](https://github.com/meijn572/dsh-qqbot/blob/87e1aab86318f0a9c9cf162edb7091a943c995de/companion/README.md)

### 实际 Profile 与请求

- 原生 `companion` Profile 按序加载 `dsh-base` 和 `dsh-web-app`，有单独的 DSH_HOME、DSH_AGENTS_HOME、workspace、SQLite 和持久设置。试用与普通启动的数据目录标记不同，原数据目录锁继续生效。原生 session/create 在未指定 preset 时实际返回 Companion Preset。保留 Web、会话与持久化、设置、凭据、模型路由、registry 和必要的上下文管理。专属 preset 仅加原生基本压缩，关闭 LLM 标题、活动调度、开发提示和文件交付提示。普通启动的 Review 默认关闭。[上游 Web bundle](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/bundle/web-app/cordis.patch.yml)
- 实际 System Prompt 仅含 Companion 认知指导、手动整理约定和人格/画像快照。已关闭默认编码 persona 和可选运行时上下文。原生必需运行时上下文仍带隔离 workspace 的路径，供原生会话保持工作目录。没有 Shell、文件策略、审批、skill、工作区指令或时间提示。其余合成 User Context 是按条件出现的 Companion 召回、冻结 pin 和 R 指令/小本本。
- 普通回合与 R 的实际 schema 一致，29 个名称为 `original_read`、`original_search`、`memory_create`、`memory_link`、`memory_merge`、`memory_read`、`memory_reconnect`、`memory_revise`、`memory_search`、`memory_soft_delete`、`memory_split`、`role_read`、`role_revise`、`role_rollback`、`pin_read`、`pin_set`、`global_pin_list`、`entry_close`、`entry_create`、`entry_list`、`entry_mark_reviewed`、`entry_read`、`entry_reopen`、`entry_update`、`review_choose`、`review_confirm`、`review_defer`、`review_evidence`、`review_members`。现有守卫仍按实际回合授权，入口写入和证据确认仍走可信 R 事务。
- 专属 Web 的 steer 经原生入口校验后，在调用 inbox 前转为 followup/next-turn。实测真实 RPC 只写一个 next-turn splice，R 未认领、原话只采集一次。保持该试用入口统一排队。未验证其他 ingress、队列编辑与崩溃竞态。
- 正常压缩和 spill 保留。Companion Preset 不挂 8192 字符的工具结果 pruner。实测一条 8487 字符的包裹材料原样到达本地模型入口并通过摘要 ACK，同批 3 片确认后提交。缺片时 cursor 保持 0。工具描述公布分页、`payload.fragment`、`next_offset`、证据视图和确认方法。
- `global_pin_list` 分页返回本 Session 的冻结引用，包括初次注入预算外的节点。实测模型先枚举引用，再按指定 revision 读到省略节点。fork 在父历史确有 pin 消息时复制该消息所引用的冻结清单与注入序号，避免清单用新绑定而模型仍看到老版本。fork 早于注入点与 compaction 后的 pin 表现尚待单独验证。

### 验收

| 范围 | 结果 |
| --- | --- |
| Core | 38 项通过，含冻结分页、父引用继承、v8 隔离备份/迁移回滚。 |
| Phase 1–5.1 | 6 项原生 Host 回归及 9 项 Phase 5.1 等价回归通过。 |
| Phase 5.2 | 11 项原生 Web 与 9 项 Desktop IPC 通过，覆盖终局、取消、flush、丢回执、小本本、pin 和冷重启。 |
| Phase 5.3 确定性 Web | 同一专属 Profile/Preset 下通过成功写入与后续关闭入口、缺片失败、全局索引与角色/继承/重启三组。成功批次 cursor 0→2，缺片保持 0。只读摘要可核对结算。 |
| Phase 5.3 无夹具 | loopback 启动入口 HTTP 303，原生 Web HTML HTTP 200，设置 API 可读。合成的外部环境凭据未继承，试用凭据入口可写。未发送模型请求。 |

复跑命令位于仓库根目录。可先配置 `COMPANION_TEST_DSH` 和 `COMPANION_TEST_PYTHON`。

```powershell
python -B companion/tests/core_test.py -v
$env:COMPANION_TEST_REVIEW_PROBE = '1'
node companion/tests/verify-native.mjs
Remove-Item Env:COMPANION_TEST_REVIEW_PROBE
$env:COMPANION_TEST_NATIVE_REVIEW = 'only'
node companion/tests/verify-native.mjs
$env:COMPANION_TEST_REVIEW_DESKTOP = '1'
node companion/tests/verify-native.mjs
Remove-Item Env:COMPANION_TEST_NATIVE_REVIEW
Remove-Item Env:COMPANION_TEST_REVIEW_DESKTOP
$env:COMPANION_TEST_TRIAL = '1'
node companion/tests/verify-native.mjs
```

真实供应商的请求编码/裁剪、模型认知效果、Electron 窗口、QQ 及自动提醒仍待后续验收。本轮只授权专属本机试用准备。
