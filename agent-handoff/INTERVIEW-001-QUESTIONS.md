# Companion 面试练习 · 23 题

[项目手册](INTERVIEW-001-GUIDE.md) · [核验范围](INTERVIEW-001-RESULT.md)

先关掉参考答案。每次只读一道题，口述 45～90 秒。答出结论后，再给一个具体反例或代码动作。让陪练先听你的答案，再展开对应小节，沿末尾的追问继续，别一次把整套答案念完。

**★ 是最容易被追问的七处。** 后端岗先做 Q12～Q19，Agent 岗先做 Q02、Q03、Q09、Q18～Q20，应用岗先做 Q04～Q08、Q21、Q23。每组最后都练一次“哪些是我亲自负责的，哪些来自 AI 辅助，什么证据能说明做到了”。

## 第一轮 · 只看题目

### 核心必会

- **Q01**　一个用户说“山顶等日出冻坏了”，隔周又说“走路时很热”。为什么不能只存一条用户偏好？
- **Q02 ★**　从用户点击发送到模型拿到记忆，中间谁决定输入有效？如果用户在队列里改了消息呢？
- **Q03**　同一轮模型连续调用三次工具，系统会检索三次吗？谁在运行 Agent Loop？
- **Q04**　原话检索和节点检索为什么分开？给一个双入口没有增加覆盖的例子。
- **Q05**　中文短句怎么做 BM25？如果只发一个“山”或一个表情，会发生什么？
- **Q06**　向量榜是 B、A、C，词面榜是 A、D、B，取三个结果会得到什么？
- **Q07**　怎么找到一个兄弟节点？共享同一句话能否证明两个节点互相支持？
- **Q08 ★**　已知 B0 为 700，B100_K 为 1500，B25 下首条加入后整帧 910，第二条很短。会送几条？
- **Q09 ★**　自动帧已经构造，用户马上取消。下次会重复发吗？用户刚说的话会不会丢？
- **Q10**　怎么防止模型给某条认知编一个看似真实的出处？如果它想保留旧证据再加一段呢？
- **Q11**　用户开新会话后，哪些理解会带过去？上一个会话临时在想的事一定能恢复吗？

### 深入追问

- **Q12 ★**　Core 已提交新节点，Adapter 等了 8 秒没收到回包。如何避免重试创建两个节点？
- **Q13**　已经有 SQLite 写锁，为什么还检查 base_revision 和 graph_revision？
- **Q14**　组织关系写入时怎样防止成环？如何允许一次修改同时拆旧边、接新边？
- **Q15**　为什么不直接从 DSH 历史现查原话？两个存储之间崩溃怎么追？
- **Q16 ★**　后台预热如何做到不等整库？节点刚删掉，几秒后旧编码才返回怎么办？
- **Q17**　DSH 声明工具可并发，为什么慢检索仍可能拖住写入？
- **Q18 ★**　Review 什么情况下能零修改成功？为什么只看预览不行？
- **Q19 ★**　模型说 review_confirm 成功就断电。重启会不会把计划执行两遍？
- **Q20**　换供应方或压缩历史后，工具结果还有机会被正确理解吗？流中断会触发写入吗？
- **Q21**　如果供应方报输入 1000、缓存读取 700、输出 200、其中推理 80，怎么统计？能换算套餐余额吗？
- **Q22**　长期记忆能否成为提示注入入口？切到 side session 后有什么保护？
- **Q23**　怎样证明 DAG 的收益超过把直接检索多取几项？B25 省下的又是什么？

## 亲自读代码的最短路线

先按下面顺序走一遍。读时把 IDE 停在右栏问题对应的条件分支上，尝试说出删除它以后会发生什么。

| 题号 | 只先读这里 | 手指停在哪一行 |
|---|---|---|
| Q02 | [index.mts](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L154-L181) | 为什么有 fresh 还得与 entered 求交？ |
| Q08 | [Recall.plan](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L321-L338) → [deliver](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/recall_frame.py#L76-L126) | 找到先取 K 再扣可见，以及遇超限 break 的地方 |
| Q09 | [recall.mts](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/recall.mts#L20-L54) | 对照 append、真实请求、turn/end 三个时刻 |
| Q12 | [Adapter 重试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L257-L268) → [Core 回执](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L276-L294) | 哪个 id 变，哪个不变？ |
| Q16 | [Warmup.run / rank](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L121-L173) | 哪一段编码在锁外，哪一段仍在主路径？ |
| Q18 | [Review._missing](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/review.py#L201-L216) → [流观察](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L255-L278) | 为什么压缩重放不能确认？ |
| Q19 | [finish](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L284-L312) → [_settle](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/review.py#L214-L235) | 哪一行首次让 cursor 前移？ |

还有时间再看 [实际故障测试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/verify-native.mjs#L801-L914)。选一条，按“制造了什么故障、期望留下哪几行、什么结果能推翻设计”复述。

## 第二轮 · 逐题展开

<details>
<summary>Q01 · 一个用户说“山顶等日出冻坏了”，隔周又说“走路时很热”。为什么不能只存一条用户偏好？</summary>

**参考回答**

第一句是情境中的经历，“怕冷”是可修订的解释。保留两次原话及来源，让同一节点的新版本增加“静止等待”这个限定。这样能查到为什么改，仍然不能从两句话推断稳定体质。

**代码或实验定位**　[Cognition.create / revise](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/cognition.py#L177-L211) · [revision 与 evidence](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L371-L395)

**接着问**　如果这两次指的其实是不同季节，你还会覆盖同一条理解吗？

</details>

<details>
<summary>Q02 · 从用户点击发送到模型拿到记忆，中间谁决定输入有效？如果用户在队列里改了消息呢？</summary>

**参考回答**

DSH 维护 Inbox 和 RPC 身份。Adapter 先过滤真实用户来源，再等 pre-step 下游返回 enter，按消息 ID 取实际进入的集合，在此前历史对齐后检索。队列草稿不是原话，真正 append 后才按实际事件捕获。这给队列编辑和未打开步骤的重新入队留了空间。

**代码或实验定位**　[agent/pre-step](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L154-L181) · [applyEvent](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/dialogue.mts#L93-L134)

**接着问**　若一次接纳两条消息，会产生几份自动召回帧？

</details>

<details>
<summary>Q03 · 同一轮模型连续调用三次工具，系统会检索三次吗？谁在运行 Agent Loop？</summary>

**参考回答**

Agent Loop 属于 DSH。普通自动入口依赖新接纳的主人输入，工具结果本身不满足条件。一次接纳批次最多一帧，可能为空。模型仍能主动调用搜索或读取工具。一个响应能提出多次工具调用，数量不能直接换算成模型请求数。

**代码或实验定位**　[自动入口](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L154-L181) · [工具入口](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L232-L275) · [工具输出](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L99-L135)

**接着问**　自动召回帧为什么不会被当作下一条用户原话永久保存？

</details>

<details>
<summary>Q04 · 原话检索和节点检索为什么分开？给一个双入口没有增加覆盖的例子。</summary>

**参考回答**

理解通常会压缩原始措辞，独立 Event 榜能找回丢失细节以及尚未建节点的经历；节点榜可以匹配跨多句的概括。024 原话导向组两榜各覆盖 23 项，重合 13 项，并集 33/55。节点导向组节点已覆盖 34/35，原话命中全在其中。这是材料覆盖，受出题方式影响。

**代码或实验定位**　[Recall.plan](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L321-L338) · [024 两组对照](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_024/README.md#L7-L12)

**接着问**　把节点榜从 3 扩到 5 能替代独立原话榜吗？你还需要什么实验？

</details>

<details>
<summary>Q05 · 中文短句怎么做 BM25？如果只发一个“山”或一个表情，会发生什么？</summary>

**参考回答**

中文用重叠双字，英文数字连续串至少三字符。BM25 结合逆文档频率、饱和词频和文档长度校正。“山”没有双字词，但向量可用时仍可编码；纯表情既无词项又被查询向量保护跳过。接纳、原话捕获和正常回答仍继续。

**代码或实验定位**　[terms / lexical](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L19-L66) · [Warmup.rank](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L148-L173)

**接着问**　同一句查询里重复十次“山顶”和文档里重复十次，效果一样吗？

</details>

<details>
<summary>Q06 · 向量榜是 B、A、C，词面榜是 A、D、B，取三个结果会得到什么？</summary>

**参考回答**

同一对象类型内从向量开始轮流取，依次 B、A、A、D，按首次出现保留 B、A、D。两榜的分值分布和尺度不同，交替法只用名次，简单可复查。向量优先本身是一种偏好，弱结果也可能占掉位置。

**代码或实验定位**　[unit / fuse](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L183-L196) · [融合测试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/retrieval_test.py#L360-L386)

**接着问**　如果只有 5% 的历史有向量，为什么结果可能向先编码的数据倾斜？

</details>

<details>
<summary>Q07 · 怎么找到一个兄弟节点？共享同一句话能否证明两个节点互相支持？</summary>

**参考回答**

若 P 指向 A 和 B，从直接命中的 A 上行到 P 再下行到 B。多个起点和方向轮询，只让组织边继续第二跳。共源靠当前版本的 Event 反查，可以同时发现“保暖”和“摄影”两种解读。交并计数没有进入排序，也不证明语义、支持或因果。

**代码或实验定位**　[反查表与 walk](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L226-L290)

**接着问**　如果 P 有一万名子节点，系统保证找到你想要的 B 吗？

</details>

<details>
<summary>Q08 · 已知 B0 为 700，B100_K 为 1500，B25 下首条加入后整帧 910，第二条很短。会送几条？</summary>

**参考回答**

增量 800，比例预算 200，低于 4096。首条增量 210，立即停止，零条。不能裁剪首条或跳去凑第二条；已有节点与关系正常保留。先去重取 K 再扣已可见项，因此固定列表反复命中也不会自动翻到第 33 条。

**代码或实验定位**　[候选池与预算](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/recall_frame.py#L76-L135) · [双上限测试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/retrieval_test.py#L205-L248)

**接着问**　如果第一条是唯一候选，B50 能把它送到模型吗？

</details>

<details>
<summary>Q09 · 自动帧已经构造，用户马上取消。下次会重复发吗？用户刚说的话会不会丢？</summary>

**参考回答**

两条链独立处理。自动帧需要自有 append、匹配的真实 Loop 请求、合格 finish、completed 和仍然可见才记账。取消后可重发；若用户消息已 append，原话仍可持久化。尚在队列里被移除的消息不算；取消回合暂存的助手回复不作为完成对话入库。

**代码或实验定位**　[自动回执](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/recall.mts#L20-L54) · [消息投影](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/dialogue.mts#L93-L133) · [原生取消测试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/verify-native.mjs#L306-L339)

**接着问**　为什么不能只用 session_id 和“曾检索过”来去重？

</details>

<details>
<summary>Q10 · 怎么防止模型给某条认知编一个看似真实的出处？如果它想保留旧证据再加一段呢？</summary>

**参考回答**

前台 original_read 给短期 view，绑定调用者、用途和实际显示的消息列表。选段需端点在同一视图内且有序，落库保存精确成员。省略 evidence 沿用原集合，传入则整体替换，要保留旧段就得把旧段和新增段一起合法提交。系统仍允许无证据写入，也不判定推断是否为真。

**代码或实验定位**　[read / select](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/domains.py#L251-L297) · [修订继承](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/cognition.py#L198-L211)

**接着问**　自动帧上的 N、S 短柄可不可以直接填进 memory_revise 的证据参数？

</details>

<details>
<summary>Q11 · 用户开新会话后，哪些理解会带过去？上一个会话临时在想的事一定能恢复吗？</summary>

**参考回答**

当前 v10 首次打开时冻结人格和画像版本，启用对应能力时还有冻结的全局 Pin。普通节点和原话可以跨会话检索；未入库且只在旧上下文里的临时理解没有完整恢复保证。独立自由文本 State 属于另一实现。

**代码或实验定位**　[会话快照](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/cognition.py#L91-L124) · [Pin 注入](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-pins.mts#L18-L73) · [版本考证](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_025/README.md#L16-L28)

**接着问**　同一会话刚修订了人格，为什么系统提示仍然是旧版本？

</details>

<details>
<summary>Q12 · Core 已提交新节点，Adapter 等了 8 秒没收到回包。如何避免重试创建两个节点？</summary>

**参考回答**

RPC id 只负责配对响应。前台写超时后若未取消，Adapter 用原业务参数重试一次。Core 用 conversation、turn 和 step:callId 查回执，工具名和参数摘要一致就返回历史结果，异参拒绝。首次业务写与结果在同一事务。重放检查排在临时 view 和版本检查之前。换了调用身份就不能依靠这套机制去重。

**代码或实验定位**　[重试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L253-L269) · [tool_invoked](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L276-L296) · [丢回复故障](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/verify-native.mjs#L863-L878)

**接着问**　如果第二次也超时，能不能告诉用户写入肯定失败了？

</details>

<details>
<summary>Q13 · 已经有 SQLite 写锁，为什么还检查 base_revision 和 graph_revision？</summary>

**参考回答**

锁串行化当前写入。模型可能在一分钟前读了旧节点，拿到锁时判断已经过时。单节点比较 head，改图还要核对图版本和涉及的对象。顶层 BEGIN IMMEDIATE，嵌套用保存点，局部失败撤销到保存点。代价是图级版本有时会拒绝无关并发改动。

**代码或实验定位**　[write_transaction](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L256-L270) · [_transaction](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/graph.py#L201-L231) · [_update](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/cognition.py#L187-L209)

**接着问**　同一请求因回包丢失再次提交，版本检查与回执检查哪个先做？

</details>

<details>
<summary>Q14 · 组织关系写入时怎样防止成环？如何允许一次修改同时拆旧边、接新边？</summary>

**参考回答**

主键挡重复，CHECK 挡自环，长环靠最终图可达性检查。在同一事务应用删边和加边，对每个新增 parent → child 从 child 递归查后代，能回到 parent 则整笔失败。原图无环时新环必含至少一条新增边。related 和共源不参与这条组织边约束。

**代码或实验定位**　[_apply_edges](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/graph.py#L305-L347) · [edge](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L395-L401)

**接着问**　读取三个月前的节点修订，能顺便恢复当时的父节点吗？

</details>

<details>
<summary>Q15 · 为什么不直接从 DSH 历史现查原话？两个存储之间崩溃怎么追？</summary>

**参考回答**

SQLite 需要稳定身份、跨会话检索和版本证据。Adapter 对同会话串行对齐，宿主先 flush，Core 在事务中更新原话、next_seq 和摘要。重启从持久化尾部按页追，回包丢失靠相同进度与摘要认重。历史缺失、继承边界异常要显式报错，不能跳过缺口继续假装完整。

**代码或实验定位**　[recoverTail / reconcile](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/dialogue.mts#L148-L207) · [save_projection](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/domains.py#L161-L202)

**接着问**　Fork 子会话里看到父消息，为什么不能把它们全部再录一次？

</details>

<details>
<summary>Q16 · 后台预热如何做到不等整库？节点刚删掉，几秒后旧编码才返回怎么办？</summary>

**参考回答**

SQLite 只在主路径读取。后台线程在锁内取不可变键、文本和代次，锁外编码，回来要检查代次和 pending 身份。删除时撤掉旧键，新修订键不同，换模型则清缓存并换代。已完成对象参加向量榜，其他仍可经 BM25 命中。查询编码、复制结果和打分仍在请求路径。

**代码或实验定位**　[Warmup](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L80-L173) · [暂停、替换与烟测](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/retrieval_test.py#L249-L338)

**接着问**　如果数据库持续新增比 worker 编码更快，你要监测什么？

</details>

<details>
<summary>Q17 · DSH 声明工具可并发，为什么慢检索仍可能拖住写入？</summary>

**参考回答**

可并发声明只允许调度重叠。TS 用 Promise 和 pending Map 管理多个请求，单个 Python Core 在 stdin 循环逐条处理。同步查询、图重建或模型编码都能占住这条处理路径。队列等待也计入 RPC 时间，超时不会杀掉已在执行的操作。

**代码或实验定位**　[工具屏障](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L232-L257) · [管道和超时](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/core-process.mts#L119-L135) · [serve](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L353-L367)

**接着问**　怎样分开测排队耗时、检索耗时和模型生成耗时？

</details>

<details>
<summary>Q18 · Review 什么情况下能零修改成功？为什么只看预览不行？</summary>

**参考回答**

当前批次按接收顺序冻结，最多 32 个 Event。预览不计交付；完整原话可分片，每片回到匹配的真实请求后才确认，最终需所有成员完整。允许确认零个计划操作，仍要通过宿主完成及游标检查。若不希望看完，可以 defer，进度不前移。

**代码或实验定位**　[覆盖与结算](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/review.py#L185-L235) · [片段协议](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/planned_execution.py#L70-L121) · [请求匹配条件](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L255-L282)

**接着问**　为什么自动帧已经出现的原话仍可能在整理时被再读？

</details>

<details>
<summary>Q19 · 模型说 review_confirm 成功就断电。重启会不会把计划执行两遍？</summary>

**参考回答**

confirm 只核对覆盖和操作数，转为 ready。正常结束还要核验持久化回合并记录终态，最后才原子应用。重启扫描未结尝试，若有可核实终态则据此结算，否则按 abandoned 处理。重复终态靠 terminal_key 认重，已完成批次和游标前缀也受检查。不能靠模型声明或一条流消息推断提交。

**代码或实验定位**　[恢复](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L37-L78) · [结束](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L284-L312) · [终态幂等](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/planned_execution.py#L231-L261)

**接着问**　另一个会话在 ready 后改图，哪些内容会回滚？

</details>

<details>
<summary>Q20 · 换供应方或压缩历史后，工具结果还有机会被正确理解吗？流中断会触发写入吗？</summary>

**参考回答**

GPT 路由先核对同账号、供应方、模型与配对条件，合格才重用响应结构。否则从保留内容重建配对，缺调用的结果降为历史数据。响应成功结束并校验工具后才释放调用；本次流在这之前中断，不会放出半截调用。前一步已提交的副作用不随之撤销。

**代码或实验定位**　[requestBody](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/responses.mjs#L36-L85) · [stream](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L81-L120)

**接着问**　为什么工具调用 ID 既要在模型协议里配对，又要在数据库里加 step？

</details>

<details>
<summary>Q21 · 如果供应方报输入 1000、缓存读取 700、输出 200、其中推理 80，怎么统计？能换算套餐余额吗？</summary>

**参考回答**

示例中非缓存输入 300、缓存读取 700、总输出 200，推理 80 已包含其中，总量 1200。没有缓存写入数就记未知。应用的帧估算、供应方 usage 和套餐余额来自不同观测层，不能用 API 单价换算订阅余额。缺记录时还要排查发包前异常和日志写入失败。

**代码或实验定位**　[usage](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/responses.mjs#L104-L116) · [记录边界](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L139-L169)

**接着问**　如果输入前缀相同，你能否把所有工具定义都记为已命中缓存？

</details>

<details>
<summary>Q22 · 长期记忆能否成为提示注入入口？切到 side session 后有什么保护？</summary>

**参考回答**

历史文本按上下文数据标示，无法凭它授权。可信 Profile、普通会话和活跃回合限制工具访问，Core 再查 owner 与会话，内部执行有工具限制。仍需承认模型可能误信历史文本，单主人数据库没有证明多租户安全。授权记录保护和原话存储保护也必须分开谈。

**代码或实验定位**　[可信会话](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L102-L126) · [指导文本](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L48-L59) · [DPAPI](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/account.mjs#L31-L62)

**接着问**　如果以后允许记忆触发外部动作，哪一层必须重新验证授权？

</details>

<details>
<summary>Q23 · 怎样证明 DAG 的收益超过把直接检索多取几项？B25 省下的又是什么？</summary>

**参考回答**

先固定同一历史截止点和查询，拿直接榜、扩大直接榜、加图三个条件，在相同材料预算下记录独有有效证据的位置、无关候选和后续工具调用，再盲看回答。024 的图增益很有限。028 的 56.01% 是 60 题新增材料 Token 降幅；原话覆盖从 67/90 到 31/90，不能用来宣称质量不变。

**代码或实验定位**　[图增量证据](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_024/README.md#L7-L12) · [计量](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_028/README.md#L9-L15) · [覆盖表](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_028/README.md#L19-L41)

**接着问**　历史回放时，下一句用户输入承接了旧助手的建议，新助手却没给那条建议，你怎么处理？

</details>
