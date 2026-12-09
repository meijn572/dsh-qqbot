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
