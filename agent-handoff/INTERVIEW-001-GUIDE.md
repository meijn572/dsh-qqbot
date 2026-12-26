# Companion 项目面试手册

[先自测，再看答案](INTERVIEW-001-QUESTIONS.md) · [核验范围](INTERVIEW-001-RESULT.md) · [固定代码树](https://github.com/meijn572/dsh-qqbot/tree/6d14745bc795bc6aa913400e9f521b6105072a9d/companion)

**白板练习**　把“这次带什么去看日出？”写在白板左边。讲清系统怎样找到过去的教训、怎样保留用户后来的纠正、怎样知道这次真的把材料送到了。能把这三件事串起来，再展开技术名词。

以下按 DSH 0.3.0-rc.2 与 RETRIEVAL-030 的单主人试用配置讲。代码链接固定在 `6d14745`。对话、分数和故障推演均为教学示例，历史数据只引用已公开的聚合实验结果。口述稿采用项目视角，个人贡献请按末节核实。

## 一、三个长度的讲法

### 一句话

Companion 让对话智能体在换会话后能找回过去的经历，保留当时说过的话，也允许它在用户纠正后修改原先的理解。

### 约 90 秒

> 我关心一个很具体的问题。用户上次说爬山怕冷，后来补充其实只在山顶等日出时冷。隔了几周，他问要带什么，助手应该想到那次经历，又不能把他概括成一贯怕冷。
>
> 项目把原话和理解分开保存。对话按消息追加，模型整理出的理解有版本，能追溯到当时哪几句。新消息进来时，程序同时查已有理解和原话。一个能找到概括，另一个能找回概括漏掉的细节。再沿记忆图找少量相关线索，按预算送给模型。如果不够，模型还可以主动查。
>
> 我会重点讲两个工程难点。第一，检索命中不等于模型收到，取消或压缩会改变上下文。第二，模型调用写工具后，数据库可能已经提交，回包却丢了。前者靠宿主事件确认，后者靠调用身份和同事务回执处理。
>
> 项目复用了 DSH 的会话和工具循环，长期数据由 Python 和 SQLite 管理。已有离线材料对照和原生宿主故障测试。真实长期陪伴能否比原生客户端更好，还需要实际对话验证。

### 约 5 分钟

**第一分钟，为什么要留原话。** 我希望助手下次见到同一个人时，能延续之前的理解，也能被纠正。比如一次登山里，“我快冻僵了”可能是真的，但“这个人不喜欢户外”是一次过度推断。如果数据库只保存最后一句概括，之后很难知道误会从哪儿来。Companion 分开记两件事。一件是当时说了什么，另一件是当时从中理解了什么。前者保留来源，后者允许修订。以后还能回到证据，判断原来的理解适用于哪些场景。

**第二分钟，谁负责什么。** DSH 已经有会话、消息队列、模型和工具循环。项目让它继续决定哪条消息真正进入对话、哪一步发模型请求。TypeScript 适配层识别可信会话，监听消息事件，挂载允许使用的工具，向 Python 子进程请求记忆。Python Core 负责保存、搜索、校验和事务。这样可以在不接在线模型的情况下，用真实 SQLite 和模拟供应方分别验证数据逻辑与宿主行为。代价是跨进程多了一条会超时的通信链，宿主和数据库也没有共同事务。

**第三分钟，一次回答怎样获得记忆。** 用户问“周六又要去山顶等天亮，打包有什么建议？”节点可能只写了“静止等待时要保暖”，原话却有“日出前风很大”。两边各搜一次能互补。词面检索保住具体词，启用本地向量后还能匹配部分改写。两个排名轮流取，保留各自靠前的结果。再从直接命中的节点向父子两层展开，可能找到同一趟出行的装备经验。图线索只带节点和关系，直接命中才提供原话候选。这样做有成本，所以还要限制数量和原话增量。拿不到细节时可以再查，程序不替模型判断“怕冷”究竟是不是稳定偏好。

**第四分钟，怎样防止记错或写两次。** 用户补充“走路时其实很热”，模型可以重新读取证据，基于旧版本提出修改。如果另一轮已经改过节点，过期写入会失败。如果是第一次写已经成功，只有回包丢失，重试应该拿到原结果，所以先查回执，再检查旧版本。另有专门的整理回合，模型提出的一组编辑先暂存，确认后还要等宿主证明本轮完成。结算成功才一起应用并推进整理进度。这样取消整理时不用撤销别的会话刚刚提交的正常写入。

**第五分钟，怎样知道有没有用。** 我会把评估拆成“能不能找到、有没有送到、回答有没有用对”。离线实验能测前两项的一部分。例如限制原话以后，节点仍可能覆盖某个标注点，但当时的语气和限定已经看不到了。工程测试可以复现取消、重启和回包丢失。两类证据都无法直接证明回答更自然。下一步最有价值的是固定历史截止时间，把之后的一段对话留出来，逐轮比较回答，并记录两边语境什么时候分岔。这样失败时才知道该改索引、材料预算，还是模型使用证据的方式。

---

## 二、用一条消息画出系统

| 谁持有状态 | 能决定什么 | 重启后的依据 |
|---|---|---|
| DSH Host | Inbox 的接纳、Session 事件、当前 Surface、Agent Loop、工具调度和模型路由 | 宿主持久化事件。Surface 指当前上下文采用的消息视图 |
| TypeScript Adapter | 哪些会话可信、何时附加记忆、哪些请求算交付、怎样把工具调用转成 RPC | 重新 attach。自动召回回执存在内存，不能直接沿用 |
| Python Core | 哪些记忆有效、怎样排序、一次修改是否合法、何时结算 | SQLite 的原话、版本、关系、投影进度和写回执。检索缓存可重建 |
| 模型供应方 | 接收请求，返回文本、工具意图与可用的 usage | 本地有历史消息和可用的重放信息。不能把订阅服务当成本项目的长期库 |

```text
主人消息 → DSH Inbox → Agent Loop 的 pre-step
                         │  只取被接纳的主人消息
                         ├─ Adapter 对齐已持久化历史 → Core 快照与召回
                         │                          ↓
                         └─ 消息 + 可选通知、Pin、至多一份召回帧
                                      ↓
                       DSH 组装请求 → 供应方流式响应
                                      ├─ 工具意图 → DSH 调度 → Adapter → Core
                                      │               结果回到下一 step ↵
                                      └─ 最终回复 → turn/end
                                                     ├─ 确认本轮自动帧
                                                     └─ 对齐 Session → SQLite
```

**先把三个单位分开。** Session 可以有多个 turn。一个 turn 可以经历多个 step，例如先读原话再回复。一次工具调用也不等于一次模型请求，同一响应可以声明多个工具。图里展示成功路径。用户入库不必等最终回复。

### 从启动到落库，分七步讲

1. **创建进程。** [host.mjs · prepare](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/scripts/host.mjs#L43-L98) 在独立 data-dir 下隔离 DSH Home、Agents、Workspace、Profile 和数据库，按选项加入订阅 Provider。[startCore](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/core-process.mts#L41-L90) 用宿主子进程服务启动 Python，传绝对路径和主体。管道每行一个 JSON，启动握手协议版本为 4。[Core.dispatch / serve](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L316-L367) 按方法表同步消费请求，回传 id、结果和可选 runs。这里的 4 与数据库 schema 10 是两套版本。
2. **挂载主体。** [index.mts · apply / agent/created](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L68-L140) 从 host.describe 拿工具描述。可信普通 Agent 才 open、attach、装配角色快照和工具。side、subagent 与内部执行有不同限制。trial 把主人 steer 改走 followup，避免把正常输入混进正在执行的步骤。
3. **确认本次输入。** [agent/pre-step](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L154-L181) 先识别有 RPC 身份的 user，调用 Review 准备逻辑，再等下游 next()。只在 enter、未取消、且候选消息 ID 仍在接纳列表中继续。Review、工具结果和纯插件唤醒不触发普通召回。一次接纳多条时按身份去重，用换行拼接当前文本，不加旧主题摘要。
4. **对齐和取材。** 先加必要的上次整理结果、全局 Pin，再 await dialogue.reconcile，随后 [automaticRecall](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/recall.mts#L55-L104) 发 memory.automatic。**此时本轮用户消息可能尚未 append。** reconcile 对齐的是已存在的事件；另把当前身份加入排除集，不能抢先把可撤销草稿写成原话。Core 返回 text、receipt、stats，只有非空 text 作为来源为 companion-recall 的 user 消息进入请求。检索异常告警后继续本轮。
5. **模型与工具。** DSH 按当前路由生成。以 GPT 为例，[requestBody](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/responses.mjs#L36-L102) 把历史和工具转为 Responses 请求。[stream](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L61-L130) 转发文本和可用推理增量，等成功终态并校验工具后才释放调用。[defineTool.execute](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L232-L275) 再检查 Agent、turn 和工具权限。工具结果回到 DSH，下一步不会把它当成新的主人提问。
6. **原话旁路保存。** [applyEvent](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/dialogue.mts#L94-L134) 只看自有连续事件。主人消息在 append 后以会话和 rpcId 标识，随后取消仍保留。助手非中断文本先暂存，只有含主人输入且 completed 的回合才纳入，身份来自会话和事件序号。记录的是可见文本及支持的附件引用，不能声称保存全部推理、音视频或工具轨迹。
7. **确认和修复。** [save / recoverTail / reconcile](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/dialogue.mts#L148-L231) 在接纳与回合结束时异步跟踪对齐。同一会话通过 Promise 串联，先确认 DSH flush，再写 Core 投影。漏事件时分页面向已持久化尾部追赶。[save_projection](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/domains.py#L161-L202) 校验预期进度和重放摘要，在同一事务内处理消息及投影。重启从已保存的 next_seq、未完 turn 等恢复。Fork 从继承边界开始，不把父会话历史再登记成子会话新原话。

**面试官问“两个库怎么原子提交”时，先承认空窗。** DSH flush 后、Core 提交前进程退出，两个系统暂时不一致。恢复依赖原事件还可读、身份稳定、进度连续。删除宿主历史或破坏序列后没有无条件恢复保证。

## 三、把记忆系统讲到能手算

### 1. 一份理解，三种时间

以虚构对话为例，E1 是“上山路上穿短袖正好”，E2 是“在山顶等日出冻得直抖”，隔周 E3 是“只有停下来才冷”。把“怕冷”改成“行进时热，停留时要保暖”，要动哪些行？

| 实体 | 键与约束 | 在这个例子里的作用 |
|---|---|---|
| dialogue 中的 Event | event_id 唯一，另有会话、source_seq、source_index 联合唯一 | 保留 E1～E3 的角色、文本与发生时间。row_id 是本库接收顺序，迟到消息的发生时间可以更早 |
| node 与 revision | node.id 稳定，head 指向 (node_id, revision)，延迟外键在提交时要求闭合 | A@1 保留原判断，A@2 写新的正文、修改理由、base_revision 和可选 related。head 变为 2 |
| evidence | (node_id, revision, segment, position) 主键，外键指向版本和原话 | A@2 可以有两段 [E1,E2]、[E3]。按成员保存，后来插入附近的消息不会自动成为旧证据 |
| edge 与 graph_state | 父子联合主键、禁止自环、反向索引；全图另有 revision | “登山”P → “保暖”A，P → “装备”B。一条边连接稳定节点；正文版本和全图变更计数各管一件事 |

依据见 [建表与外键](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L354-L405)、[追加保护触发器](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L227-L238)、[创建、修订与角色回滚](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/cognition.py#L177-L224)。表中箭头是示意，不代表实际 ID。

**怎么知道引用没有被编造？** 前台 original_read 先读锚点所在会话内相邻的原始记录，发一个绑定调用者和用途的短期 view。模型只能在同一 view 内按显示顺序指定首尾。Core 保存该切片的确切 ID 列表。锚点可以来自其他历史会话。[Handles](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/domains.py#L45-L62) 限时、限量，进程重启失效；已落库的证据不依赖它继续存在。[read / select](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/domains.py#L251-L298)

**两个反例要主动说。** 创建节点允许无证据；有证据也只能验证引用来源，不能证明“怕冷”这个推断成立。修订时省略 evidence 沿用旧集合，显式传入则完整替换，传空数组会清空新版的引用。若要同时保留 E1、E2 和新纠正 E3，必须提交完整集合。[工具契约](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L142-L149)。读旧版时，正文和证据属于当时，父子、绑定、删除状态等由当前图拼上，无法直接还原历史全图。[Graph.read](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/graph.py#L91-L106)

### 2. 一次检索的五个决定

先记住[启动默认值](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/scripts/host.mjs#L67-L82)。直接节点 N3、独立原话 E3、图独有节点 G3 都是上限。E3 只管独立入口，节点来源还会增加原话。最终有 K32、B25 和 4096 三道限制。

**① 固定这轮能看见的数据。** [Recall.snapshot / plan](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L293-L339) 在一次 SQLite 读事务取得 graph_revision 和最大 dialogue.row_id。原话按新增行更新倒排。图变更时重读有效普通节点、版本关系、边和当前证据，保留未变 head 的词项，移除过期键。事务结束后才排序。别把它形容成“所有表逐行实时增量”，频繁改图仍有重建成本。

**② 分两个语料库查。** 节点榜只索引未软删除、未绑定角色的当前版本；Event 榜直接查原话，未整理材料也能命中。二者使用同一批新输入。[terms / Index.lexical](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L19-L66) 按中文连续双字、至少三字符的 ASCII 字母数字串建倒排。例：“山顶等日出”变成“山顶、顶等、等日、日出”。查询词重复出现只计一次。对每个命中词，累加：

```text
IDF = ln(1 + (N - df + 0.5) / (df + 0.5))
贡献 = IDF × f × (1 + k1) / (f + k1 × (1 - b + b × 文档词数 / 平均词数))
k1 = 1.2，b = 0.65
```

这里 N 是本榜扣除排除项后的文档总数，与取前三个节点的 N3 无关。df 是包含该词的文档数，f 是它在这篇里的出现次数。稀有词更能区分文档，重复十次不会加十倍分，长文也不会因为字多就一直占优。代价是改写、指代和单字可能完全没有交集。

**③ 可选语义补充。** [LocalBGE](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/local_bge.py#L7-L45) 校验本地文件，查询带检索前缀、文档不带。超长向量输入保留前 511 个词元并加结束符，完整原话仍在库里。[编码输出](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/local_bge.py#L61-L72) 取首位置表示；[rank / unit / fuse](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L148-L196) 做单位化和点积。向量榜 [B,A,C]，词面榜 [A,D,B]，交替流为 B,A,A,D,C,B，去重取三是 **B、A、D**。先各自排序，向量先出，同分按键。节点和消息各自融合，不跨类型比原始分。启用向量时即使匹配很弱也可能有结果。

**④ 图只从直接节点出发。** [GraphView](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L198-L253) 先建 parent/child、当前证据的 Event 反查、前后版和 related 正反向索引。[walk](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L255-L290) 把每个起点的各方向迭代器轮流推进。同一层先走完或用尽全局 512 次邻接检查，只有父子能走第二跳。路径内不回头，保留不同路径。按发现顺序保留最多 3 个图独有版本，未计算图相关性总分。高连接起点、重复来源、自环候选都可能消耗检查，公平轮询也不能保证每个起点有一个展示位。

- 假设这次只直接命中 A。A ↑ P ↓ B 得到兄弟线索“防风外套放在包顶”。如果 B 也直接命中，就补路径，正文只发一次。图独有 B 不贡献证据池，但它引用的某句也可能独立进入 Event 榜。
- 假设 A 引 E1、E2，另一节点 D 引 E2、E3，三条正文分别长 10、20、30 个字符。共源 Event 比为 1/3，文本比为 20/60。每个节点先对自身成员去重，后台存交并数。两项都不参与打分，不代表支持、反驳或因果。D 可能讲的是拍照时间。
- 多条关系可以并存。组织边表示从大概念走向具体理解，版本引用是历史联系，共源来自反查。只有组织边要求无环。[reconnect](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/graph.py#L305-L347) 在事务内先构造最终边集，再从每条新增边的 child 用递归 CTE 查能否回到 parent，能回到就回滚。仅靠 SQL 的 parent ≠ child 挡不住三节点环。

**⑤ 最后才决定发给模型什么。** [ordered / deliver](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/recall_frame.py#L36-L86) 对同名次先放独立 Event，再放对应直接节点的原话，节点内按发生时间等排序。若独立榜为 [E2,E4]，直接节点来源为 [E1,E2]、[E2,E3]，则顺序为 **E2、E1、E4、E3**。E2 正文只出现一次，两个节点的组归属都在，组内仍按证据顺序。不同 ID 的相同文字保留。

### 3. 预算是怎样吃掉一条关键证据的

先按上述顺序截到 K=32 个唯一 Event **再**扣掉已可见的部分。K 外消息不会因为前 32 条已见就自动递补。B0 放新增节点全文、关系和必要的已有来源归属；B100_K 加入这个池里所有缺失的完整消息。二者都序列化后计数，包括角色、时间和出处。默认增量预算取两者差值的 25% 和 4096 的较小者。[render 与停止逻辑](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/recall_frame.py#L88-L135)

> 假设 B0 是 500，B100_K 是 1300。B25 只有 200。试加 E2 后全帧 640，再加 E1 达 735，第二条放不下。即使后面的 E4 只需 20，也在 E1 处停止。实际增量 140，组标“部分”。若缺失池只有一条且正增量，B25、B50 都放不下它。原话直达有候选也可能零交付。

B100 仍受硬上限。K 或 Token 硬上限 为零时只关闭新增原话。[TokenCounter](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/recall_frame.py#L14-L34) 优先用已校验的本地 o200k_base，缺依赖或词表则按 UTF-8 字节数除三向上取整。**4096 管的是估计新增原话，管不到完整节点、所有工具定义、历史对话和回答。** 每试一条都重新渲染，成本随候选数和正文长度增长。

### 4. 看见、记住、能引用是三件事

| 信号 | 可以推断 | 还欠什么 |
|---|---|---|
| stats 有 direct、hits 或 graph | 找到了候选 | 可能被上限或去重挡下 |
| Core 返回非空 text 与 receipt | 计划发给模型 | 宿主可能还没进入循环 |
| Adapter 提交自动回执 | 匹配的帧进入本轮请求，且宿主满足完成条件 | 无法证明模型理解、采信或回答正确 |
| 手动读取产生 view | 在该执行上下文可按范围选证据 | 仍要调用工具、检查版本并提交 |

[自动帧确认](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/recall.mts#L16-L54) 用 Session 对象隔离状态。自有 append 时核对消息身份与正文，在 llm/stream 中检查原生循环、同一 signal、消息 ID、来源和文本。收到非 error/aborted 的 finish，且对应 turn/end 为 completed、没有取消、Surface 代次和序列仍有效，才保存回执。**一个看起来相同的压缩请求不能代签。** 这也不是模型服务器提供的逐字已读凭证。

已见 A@1 可以继续作为图起点。A@2 另发，旧节点发现新关系可以只补路径。若 A 曾交付第 1～12 条，B 引用第 3～14 条，在预算容许时只发 13、14，注明承接。普通会话已有的自有消息按当前 Surface 另算。新 Session、Fork、重启、替换代次变化或既有帧序列消失时保守重置，压缩摘要不算可见原话。这里没有给手动工具、Pin、Review 建一个全局“已读”标记。[重置与注入](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/recall.mts#L55-L104) · [重叠测试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/retrieval_test.py#L70-L92)

模型看到的是短句柄、正文和路径。自动帧的短柄不能直接当 memory_revise 的 node_id。要写回时可能得通过 memory_search 再定位。[手动节点查找](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/graph.py#L123-L198) 用字面包含和带版本检查的导航游标，[手动原话查找](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/domains.py#L204-L250) 按空白拆词、子串 OR、时间倒序和水位分页。**手动查找没有复用自动双榜。** 这是现有体验成本，不能宣称统一搜索已经全部落地。

## 四、前台写入和 Review，拿同一种故障对照

### 前台写成功，回包丢了

假设 step 2 的调用 c7 将 A@1 修订为 A@2。数据库提交后管道回包丢失，模型还看不到成功结果。

- [Adapter 的写重试](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L253-L271) 只对前台写的 CoreTimeout、且未取消，原参数再试一次。第二次 RPC 有新的通信 id，业务键不变。业务键由 conversation、turn、拼了 step 的 callId 组成。换 step 是新意图，不能仅凭相同文本去重。
- [Core.tool_invoked](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L276-L296) 对工具名和参数做摘要。先在事务中查 foreground_receipt。同键同摘要返回存过的结果，不再解析过期 view，也不重查已变的 base_revision。同键异参报冲突。首次才执行并把业务结果和回执一起提交。失败在提交前则没有“成功回执”。
- 这能约束**同一身份的数据库副作用**。不同 ID 重述同一件事仍可能创建重复节点；超时和取消都不能断言数据库未提交。[原生故障场景](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/verify-native.mjs#L855-L879) 故意丢掉前台创建回复，检查一次提交。

### 同会话 Review，为什么“确认”之后还可能失败

```text
普通 turn 选择 start → Inbox 插入下一 turn → 固定批次与 attempt
     → 成员预览 → 完整片段分次交付 → 暂存 0 到多项操作
     → review_confirm → ready → 宿主核验已持久化终态
     → 事务重放计划 + 关闭批次 + 推进 cursor → 后续提示结果
```

1. [choose / prepare](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L105-L189) 检查候选和并发状态。前一轮正常结束才允许开始，混入的用户输入重新排队。[Review.prepare](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/review.py#L33-L62) 按 owner 全库 row_id 取游标之后最多 32 **条消息**，复用未结批。end_at 是本批末尾，snapshot_through 是冻结时全库上界，查旁证可越过本批但不能越过上界。迟到原话会有新 row_id。
2. [page / _missing](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/review.py#L185-L212) 返回预览和缺失位置。[material / acknowledge](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/planned_execution.py#L70-L121) 按序列化字符串每段最多 8192 字符取原话。下一段依赖上一段已确认。[tool / llm/stream](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L226-L282) 根据实际工具调用和 delivery_id、payload 摘要，在同一轮原始 Agent Loop 请求产生首个合格流事件时确认匹配材料。压缩重放即使带同一段文本也不能签收。这个确认比普通自动帧的 turn/end 确认更早，服务于下一次取片。
3. [tool / confirm](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/planned_execution.py#L142-L223) 读只见已提交状态。写按调用身份暂存并冻结证据，必要时预留新 ID。原生前台 Session 下用 SAVEPOINT 试跑计划再撤回试跑效果。确认要核对操作数和全部成员交付，可零写入，也可 defer。**当前版允许不写，成功结算仍要求全批读完。** 外层确认不是每条消息的人类式理解标记。
4. [finish](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L284-L312) 核验未超时、未取消、真实请求、completed、flush、持久化起止事件及专属提示、计划 ready 等。记录 native_terminal，再请求 finish。[_finish / _apply_operations](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/planned_execution.py#L231-L280) 在有写操作时核对起始图版本，重放有序计划。[_settle](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/review.py#L214-L235) 同事务核对批次前缀和旧 cursor，应用后推进至 end_at 并完成批次。
5. 若计划冻结后另一会话改了图，含写操作的计划可能失败。嵌套事务撤回全部试图应用的修改，保留失败状态，游标不前进。另一个会话的成功操作不受影响。终态回包丢失可查 status；[冷恢复](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L37-L78) 对记录过的成功终态重验宿主历史，缺乏证明则 abandoned。恢复失败会禁用 Review。[结算通知](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L215-L224) 对未知结果明确要求先查记录。

### 不同生命周期别混讲

| 机制 | 实际行为 | 常见误解 |
|---|---|---|
| 人格、画像 | [首次开会话](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/cognition.py#L91-L123) 冻结两个 role 节点版本，后续 role_read 可以读最新值。回滚通过新修订保留轨迹 | 修改会热替换所有已有会话的系统提示 |
| Global Pin | [nativePins](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-pins.mts#L18-L85) 恢复冻结项和注入序号，按序列化字符串长度控制首批，缺失可列举。Fork 可继承父会话的旧 Pin，Surface 丢失时可重注 | Pin 等于向量命中；contextual 绑定会自动匹配 |
| State | [025 核对](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_025/README.md#L16-L28) 记录另一实现和模拟 Hint。此处 v10 无 current_state 或 state_replace，自动查询也不拼它们 | 项目历史文档出现过就等于当前可用 |
| Activity | [可选模块](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/activity.py#L7-L24) 被前台完成事件触发，一次邀请，允许沉默。[trial 禁止 activity-delay](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/scripts/host.mjs#L226-L233) | 有常驻后台自主对话调度器 |
| internal、followup 与 Exploration | [execute](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L184-L207) 分别处理隔离运行与提交后续消息，submitted 只说明已提交。[Exploration](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/exploration.py#L25-L64) 是独立执行上下文，复用计划协议；[Core 暴露 RPC](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L316-L339)。未在普通入口看到自动安排 Exploration | 所有这些都在普通聊天后自动运行 |

## 五、后端面试最有用的边界

以下每行左侧可从代码核实，右侧是工程推断和仍需验证的风险。

| 代码行为 | 可以据此判断什么，哪里还没验证 |
|---|---|
| [工具调度](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/index.mts#L236-L269) 只把 role_read、memory_read、pin_read、global_pin_list、original_read、review_members 列为可并发。[CoreClient](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/core-process.mts#L112-L136) 按 id 管多个 Promise，Python 管道循环串行执行 | TypeScript 可以有多个未完成请求，不能据此声称多条 SQL 同时写。读工具也可能产生短期句柄或交付记录。慢请求可能拖累后续请求 |
| [write_transaction / open_store](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L256-L292) 启用外键，顶层 BEGIN IMMEDIATE，嵌套 SAVEPOINT。[图事务](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/graph.py#L201-L232) 核对图和对象版本 | 写锁避免同一时刻争写；版本检查拒绝基于过期事实的操作。图级检查保守，两个互不相关的写也可能冲突。未测多租户吞吐 |
| [迁移入口](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/store.py#L314-L349) 按 application_id 与 user_version 识别，支持既有 3～9 的升级链，新建 v10，拒绝不支持版本或陌生非空库 | v11 库不能直接拿来跑。已有数据升级应先一致性备份并在副本上验证，不能改版本号强行打开 |
| [Warmup](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/retrieval.py#L69-L181) 单个后台线程持有不可变键和文本，Condition 保护队列与结果。锁外编码，代次和待处理键都匹配才写回；每四项让出约 10 ms | 旧版本在途结果不能覆盖新正文。新增 Event 增量排队，节点按 (ID, revision) 失效，模型版本变更刷新，重启重算。停止最多等待一秒，不能强制打断底层算子 |
| [BGE 显式启用](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L91-L104)。未配置 disabled；warming 时使用已就绪子集，全量 BM25 仍参与；ready 表示当前快照完成；失败 failed 回退。无中英文或数字时不算查询向量 | 用户仍要等当前查询编码和全表点积。M 个就绪向量、维度 d 的点积是 O(Md)，另有快照复制和排序。小模型便于本地复用，缺少大库延迟、内存和跨模型质量对照 |
| [启动和单次 RPC 各有 8 秒等待](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/core-process.mts#L96-L135)。[GPT 请求](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L61-L82) 有独立信号和截止时间。[Review 计时器](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/adapter/native-review.mts#L170-L178) 到期请求取消并保留队列 | 三个计时范围不同。RPC 超时删除 pending 不会中断在跑的 Python。向量预热移到后台仍有同步快照和 CPU 竞争 |
| [历史重放](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/responses.mjs#L36-L85) 核对账号标识、模型、版本格式和调用配对。不满足则重建能配对的调用，孤立结果作为历史数据保留。[工具放行](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L98-L120) 校验名称、命名空间、ID、参数类型 | 流中途中断不会提前放出本响应未完成的调用。此前 step 已提交的前台写依然存在。不同供应方切换、历史同名调用 ID 和复杂压缩组合仍值得测 |
| [usage](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/responses.mjs#L104-L116) 普通输入用总输入减有效缓存读取；输出含推理子项。[记录](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/provider.mts#L139-L169) 在流处理 finally 尝试追加日志 | 未报告 cached 时单列未知，不能断言全冷。推理不能重复相加。鉴权、目录或构造请求失败可能在记录区之前，日志本身也可能写失败。无订阅百分比换算依据 |
| [本机授权](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/gpt/account.mjs#L31-L62) Windows CurrentUser DPAPI 保护账户记录。[owner 和会话校验](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/core/main.py#L199-L225) 配合可信 Profile、工具白名单和显式回合检查 | 这是一人一库的宿主信任边界。DPAPI 不等于 SQLite 加密，提示“历史只作数据”也不能证明消除了提示注入。不要宣称已做多用户强隔离 |

**如果只能讲一个故障，讲丢回包。** AI Agent 岗再补“为什么压缩不能代签”；AI 应用岗再补“为什么高召回也会答错”；后端岗再补“为什么 BEGIN IMMEDIATE 之后还要查版本”。

## 六、拿实验解释选择，别把材料覆盖讲成答案准确率

**为什么把第一轮召回交给后端？** 让模型每次先判断要不要查、再选工具和拼参数，会消耗输出和后续请求，也可能一句都不查。现在后端先送一批，模型可以忽略或追查。代价是每次接纳都有检索工作，还可能引入干扰。没有对等的真实回答和请求记录，暂时无法断定哪种策略日常更省。

### 最值得记住的对照

**两条入口是否比只加深节点榜有用？** [024 结果](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_024/README.md#L7-L12) 和 [样本构造](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_024/README.md#L56-L67) 来自两个旧历史窗口，借助合成会话容器和标注目标复核检索材料。

- 原话导向的 42 题共 55 个目标，节点前三和原话前三分别覆盖 23 个，重合 13 个。并集 23 + 23 − 13 = **33**。只把节点增至五个仍为 23。这个结果支持保留独立原话入口。
- 节点导向的 18 题共 35 个目标，节点前三已覆盖 34 个，原话前三覆盖的 10 个全在其中。题目如何构造会改变结论。
- 从两个节点起步的图对照在前一组交付 109 个图独有节点，增加两项，来自同一经历在两道题里的复用，且直接榜第三位本来也能找到。另一组没有新增。**目前能辩护的是有解释路径和导航能力，不能宣称 DAG 已证明有稳定的远端增益。**

**为什么先试 B25？** [028 控制变量](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_028/README.md#L9-L15) 固定上述 60 题、90 个题内目标、双榜与图、每题空上下文，以本地 o200k_base 统计新材料帧。一个目标在题内去重，跨题可重复。其完整来源允许区间，并未加入 030 的双上限。

| 原话比例 | 60 题新增材料 Token | 节点或原话覆盖 /90 | 原话覆盖 /90 |
|---|---:|---:|---:|
| B0 | 29,783 | 54 | 0 |
| B25 | 46,646 | 63 | 31 |
| B50 | 66,315 | 64 | 48 |
| B100 | 106,043 | 67 | 67 |

[028 成本和覆盖](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_028/README.md#L19-L41) 显示 B25 相对 B100 少 **56.01%** 材料 Token，却少了 36 项原话覆盖。若任务要还原措辞或核实限定，B50 可能更合适。[同名次换序](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_028/README.md#L43-L54) 仅改为节点来源优先，B25 变成 46,746 Token、58 项并集、22 项原话。相差仅 100 Token，材料分配却不同。这解释了 Event-first 的选择。未计固定工具、历史缓存、输出和订阅扣减，未测用户满意度。

**为什么还有 K 和硬上限？** 百分比无法限制长尾。[030 复核 028 冻结结果](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/RETRIEVAL-IMPLEMENTATION.md#L23-L33) 的 B100 候选条数中位数 23、P95 为 43、最大 65；全量增量中位数 1043、P95 为 2457、最大 4286。9 题超过 32 条，1 题超过 4096。K 会先改变比例预算的分母。不能拿上表直接预测 v10 当前实现的截断率。

**为什么暂时不上额外门控？** [027 输入线索实验](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_027/README.md#L5-L22) 含旧题和合成反例，比较的是能否单靠输入判断线索充分性。罕见签名可能与主题无关，“还像上次那样”又可能很重要。IDF 没有稳定胜过简单的长度基线，不能据此关闭一轮检索。BM25 内部仍使用 IDF。没有试验排除未来更好门控的可能。

**为什么先用小 BGE？** 有已校验的本地文件，可以在同一机器验证语义改写、缓存失效和断网退化，不必增加在线付费服务或向量数据库。[工作线程与真实编码烟测](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/tests/retrieval_test.py#L249-L369) 验证的是机制和少量合成句。真正有说服力的下一步是给各方案同样的上下文和算力预算，对比 BM25、混合、加图和扩大直接榜，标出有增量价值且直接榜排名靠后的证据，同时测干扰、延迟和工具续轮。

### 怎样判断一个坏回答坏在哪

1. **候选没找到。** 看直接榜、图路径和向量状态。试查手动原话和缺失词，区分“库里没有”和“排名靠后”。
2. **找到了却没交付。** 复查 K 前后、已见集合、首条超限、出处标记和实际模型消息。计划日志不能代替真实请求。
3. **送到了仍回答错。** 检查原话是否根本不支持这个判断、新旧修订是否同时出现、用户是否改变限定。模型可能忽略证据，继续加候选未必有用。

[REAL-TRIAL-002 准备提交](https://github.com/meijn572/dsh-qqbot/blob/ceb48007491f138ae9c802115aa1ad3fd77f901c/companion/experiments/real_trial_002/README.md#L24-L46) 是另一条试验线。冻结 T 前历史、隔离旧回复、限额保护和对照页属于准备工具。真实导出和账号链路尚未在该任务完成。即便未来完成，旧客户端模型、系统提示、记忆状态可能未知；用户下一句如果承接旧回答而新回答走了另一条路，必须标出语境分岔。

## 七、简历与贡献边界

### 可选项目描述

按岗位选两三条，确认自己能画出相应流程再用。下列句子描述项目产物，主语换成“我”之前需核实参与范围。

- **Agent 工程**　基于 DSH 原生 Agent Loop 接入跨会话记忆，在用户消息接纳后自动补充材料，并通过宿主请求与会话终态确认交付，处理取消、压缩和重启后的重复召回。
- **AI 应用**　对认知节点与原始消息分别检索，结合 BM25、可选本地 BGE 和两跳图导航，按完整消息与序列化增量控制原话交付，保留按需追查能力。
- **后端**　用 SQLite 追加式原话、版本化节点和有序证据成员支持可追溯修订。结合调用身份、请求摘要和同事务回执处理前台写入回包丢失。
- **可靠性**　为同会话整理区分材料确认、计划暂存和最终结算，用版本检查与事务控制批量修改和游标推进，通过原生宿主故障场景检查恢复行为。
- **实验分析**　如果实际负责过该分析，可写“对比 60 题冻结材料的交付预算，B25 相对全量少 56.01% 新材料 Token，标注目标并集覆盖由 67/90 降至 63/90”。保留“离线”限定及[原始口径](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/experiments/retrieval_028/README.md#L19-L41)。

### 被问到 AI 写了多少，怎么回答

> 项目使用了工程 Agent 辅助编码和测试。我能明确归于自己的工作是【亲自提出或拍板的取舍】，当时依据是【一个能复述的反例或实验】。在【具体文件】中，AI 辅助完成了【真实工作范围】。我本人通过【亲自做过的代码走读、测试或复核】确认了【具体性质】。还有【未验证项】没有结论。

不要背括号。若只做了需求讨论和方案评审，就只说这两项；阅读本手册不等于亲自复现故障。最好的证据是能画出一次失败、解释替代方案，并明确哪一步由谁验证。

| 暂时别写 | 安全、准确的替代表述 |
|---|---|
| 独立从零开发整个 Agent 框架 | 基于 DSH 构建记忆系统，分别说明设计、验证和 AI 辅助编码的边界 |
| 已上线服务大量用户，支持高并发多租户 | 单主人、本机 SQLite、隔离宿主验证 |
| 节约 56% 订阅额度，答案准确率接近全量 | 指定离线原型材料 Token 下降，原话覆盖也下降 |
| DAG 显著提升长期陪伴质量，效果超过 ChatGPT | 图提供可解释的跨层路径，真实回答对照待做 |
| 永久不丢记忆、端到端恰好一次、全链路异步 | 按持久化记录恢复、同身份写回执、后台历史编码、同步查询 |
| 已有 v11 State、选择性批量 Review、默认开启向量 | v10 会话快照与 Pin、全批交付结算、显式启用向量 |

**最后练习。** 只看白板上的三个词“原话、理解、回执”，讲两分钟。让对方依次打断你，问“用户取消了呢”“消息没变但版本变了呢”“你怎么证明模型用对了”。如果三次都能答到不同层次，就可以进入[题库](INTERVIEW-001-QUESTIONS.md)。
