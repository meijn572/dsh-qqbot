# Chat 会话交接 — 2026-12-12

## 当前状态：Phase 5.3 已验收，等待主人真实试用

这是 Chat→新 Chat 的上下文交接，不是 Codex 新任务，不改变 TASK 授权。主人因旧会话过长、客户端输出慢而换会话。接手后先读本文及 RESULT 最新段落，按主人的新请求行动，不自动启动开发。

- 仓库 meijn572/dsh-qqbot；通信分支 agent-handoff；工程分支 refactor-008-phase5。
- 最新交付提交 87e1aab86318f0a9c9cf162edb7091a943c995de（Phase 5.3），SQLite v9。前一正式接入 bb1a640cb0d65773450e19f5824805be26ce27fd（5.2），探针 a29c0dd582adf666ed408974b7a26e1c47463287（5.1），Phase 4 基线 d2fbbf34e7ca6f5b9eabbd4a0747f94db5e7f44c。
- TASK 最新 5.3 提交 c6e531ae1460cebed17f41048ddaf959d6c13a26；RESULT 最新 blob b172daf30816761c5340a370e066a3697517fcd4。工程龙报告 38 Core、6 旧 Host、9 Phase5.1 等价、11 Phase5.2 Web、9 Desktop IPC、3 专属 Web 场景通过，无夹具真实配置启动至 HTTP 303/200 和设置 API，未调用真实模型。
- Chat 已审查实际 trial-profile.mjs、host.mjs、native-pins.mts、index.mts 改动及测试断言，认可隔离试用，不代表独立跑过测试或生产放行。暂无新 TASK，无需继续使唤工程龙，先观察真实模型。
- 试用说明：[README](https://github.com/meijn572/dsh-qqbot/blob/87e1aab86318f0a9c9cf162edb7091a943c995de/companion/README.md)，[RESULT](https://github.com/meijn572/dsh-qqbot/blob/agent-handoff/agent-handoff/RESULT.md#L714)。

## 协作约定

主人是方向和决策者，Chat（架构龙娘）讨论方案/独立审计，Codex（工程龙）读代码、独立判断及实施，Dot（豆龙）监听通信 PR #1 的 RESULT 更新并通知。主人手动唤醒 Codex。Chat 用 GitHub 连接器直接写通信分支 TASK，读 RESULT 与工程分支实际 diff/源码独立审计。用户说「看看」通常是检查新 RESULT 和实际交付，不是自动授权下一阶段；「写入」才落任务，先核对最新 blob 和分支。保持旧报告、不改 main、不碰生产数据。讨论尽量简洁、通俗，不让主人成为搬运工；不把确定性测试说成真实模型验证。不要擅自花费真实模型额度。

## 试用怎么开始

Windows/PowerShell，已检出最新版 refactor-008-phase5 时从仓库根目录执行（安装路径按实际修改）：

```powershell
$state = Join-Path $env:LOCALAPPDATA 'CompanionTrial\trial-01'
node companion/scripts/host.mjs --trial --install "D:/ds_harness" --python "D:/python/python.exe" --data-dir "$state" --persona "请用中文陪我聊天，语气自然。"
```

建议按 README 用独立 checkout，首次人格可用 --persona-file UTF-8 文件，支持 --initial-profile-file，重启同目录无需重复人格。默认整理超时 300 秒，--review-timeout 30–1800。浏览器自动打开 127.0.0.1 临时端口，或终端 dsh web: 地址；不要公开带本机认证信息的 URL。设置→模型，自己配置支持的路由/凭据，再在输入框选模型；不继承旧凭据。Ctrl+C 关闭。独立数据目录开展新实验。真实配置已启动验证，实际主人聊天尚未确认。

聊几轮后自然语言「请整理一下近期经历」，正常回合 review_choose start/defer 决定是否进入同 Session 整理。自动提醒关闭。只读检查（另开终端）：

```powershell
& "D:/python/python.exe" -B companion/tests/inspect_db.py "$env:LOCALAPPDATA/CompanionTrial/trial-01/companion.sqlite3" --summary
```

去掉 --summary 查看完整原话、索引/边/修订/证据、入口、角色、pin、批次/游标。ready 是已确认未提交，completed + receipt 才是实际提交。先少量控制变量，再日常自然聊天。不要把个人真实原话、凭据、登录态、记忆数据上传公共仓库。

## 已确定的核心设计（不重新争论已定事项）

目标：高自主陪伴 Agent，而非工作型 Agent 或预写角色剧本。重构先建目标架构最小骨架再迁移经验，不继承旧系统的历史混杂。Python Core 独立，TS DSH Adapter，私有 UTF8 JSON-lines，SQLite；DSH 原生 Session、Agent Loop、队列、工具、事件、取消、持久化、界面。QQ 仅未来外部适配层。禁止另造 SessionRuntime/Agent Loop/通用工作流。单主人记忆域跨 Session 共享。

- 原话：真实用户入场（含取消），成功普通回合实际持久化的助手文本；排除合成输入、内部整理、工具/推理、被打断助手输出。附件存引用；真实看到与原生持久化区分。稳定 ID/来源坐标和摄取顺序，append-only、幂等捕获，独立原话查询。
- DAG：按语义/认知作用组织，不按压缩 L1/L3、固定类别、深度或 ishub/member 划分。node 是精炼有意义的自然语言索引（事实/事件/主题/理解/判断等），可独立、多个父。parent→child 表示沿当前认知脉络有用的下级阅读入口，不是可能相关/相似，也不是严格分类树。不设 edge type；相似性通过检索；未验证潜在线索放小本本。可以调整、合并、拆分、软删除，稳定 ID/revision/历史，原话证据冻结同会话连续片段、可跨会话多片段。无隐式继承证据/自动展开所有后代。
- 主对话真实新用户回合少量自动召回（允许零），后续自主多轮检索 DAG 与完整原话，避免重复提醒。当前检索以字面关键词/中文 bigram、DAG 有界遍历为主；质量需实测。
- 人格、主人画像是独立受保护角色节点，非固定维度，无第三关系角色。新逻辑 Session 固定最新角色 revision 进入 System Prompt，旧 Session 不反复覆盖，修改凭工具回执更新当下认知。证据/理由、版本与回滚保留；记忆不产生权限。
- 持续事件 global pin 由模型自主选少量重要普通节点，新 Session 一次性合成 User Context 注入冻结的 binding/version 与 node/revision 索引正文，详细按需查。不展开后代，不进入原话。contextual pin 不自动分类。global_pin_list 能列举冻结快照预算外索引，memory_read 指定 revision。
- 新增整理 A/R：必须同一个主 Session，利用真实聊天上下文与相关经历。普通 A→整理 R→普通 B，后续输入排队，其他会话可继续。允许原生提前 claim B，只要求其实际推理/工具执行等待结算。正常与整理共用工具（主人明确否决为整理单独清空工具环境）；可信 Host 根据真实 Session/turn/run 选择即时写入或暂存事务，不能由模型声明身份。可见不等于可执行，阻止绕过事务与误外发；主人能看原生内部记录。
- 固定全局摄取批次（最多32成员），冻结原话快照 fence，重试同范围，需完整原话交付（实际模型请求内容/摘要核验，非单纯工具返回）及显式 confirm，零操作合法。实际原生 completed + flush + 持久记录 + 可信终局后，原子提交暂存图/入口/角色/pin 与游标，版本 CAS。失败取消超时未知终局不推进游标，撤销暂存权限，可靠恢复/幂等回执。主会话上下文不全量冻结，批次外可做背景而非冒充本批证据。
- 小本本 independent exploration_entry：自然语言未来关注/待观察问题，open/closed，版本与审视凭据；每次新增整理主动带 open 全文（12k 字符预算，超出明确遗漏并分页），不是 DAG 节点，不做任务清单、强制审视、类别或评分。模型发现潜在长期价值可在 DAG 写带不确定性的当前认识并在小本本留下以后观察方向，不强制一一对应或复制。新证据出现时主动联系旧入口，修订/关闭/反驳；没有新证据不强制回顾。入口注入本身不算审视。
- 独立 Exploration B 保留按需，需具体抓手；主人否决定期独立随机抽样回顾，因为无索引遗漏抽不到，有匹配算法应该进 DAG 搜索。常规新增整理未来采用提醒+模型自主开始/暂缓，有新材料才考虑；不强制 8 条/30 分钟，不定期强制产出。目前试用手动触发，自动调度尚未启用。

## Phase 5.3 具体实现及未验收边界

- 原生专属 companion Profile（dsh-base+dsh-web-app）/默认 Companion Preset，独立 DSH_HOME、DSH_AGENTS_HOME、workspace、SQLite、配置和本机 loopback；试用/旧 launcher 数据目录标记不同，锁防并发。非 fixture 真实启动不携带旧环境变量凭据，但并非操作系统安全沙箱。试用配置关自动调度、LLM 标题、编程 persona、无关 Shell/文件/技能/计划/子代理等。保留基本压缩与 spill，不挂默认 8192 字符工具结果 pruner；实际 8487 字符包裹材料到确定性本地入口验证 ACK。
- 实际请求 29 个 Companion 工具（ordinary/R 列表一致）：original_read/search；memory_create/link/merge/read/reconnect/revise/search/soft_delete/split；role_read/revise/rollback；pin_read/set；global_pin_list；entry_close/create/list/mark_reviewed/read/reopen/update；review_choose/confirm/defer/evidence/members。System Prompt 为 Companion 指导+手动整理约定+角色，原生必要 workspace 路径仍在 User Context。
- 试用 forceNativeQueue 在 agent/created 将 agent.steer 映射为 agent.followup（native next-turn），实际 RPC 验证无重复入场、R 不认领；其他 ingress/队列编辑/崩溃竞态未验证。非试用旧 pre-step 补排仍有丢消息窗口，不把它视为生产安全。
- v9 native_review、session_pin_context、session_pin_item。新 session pin 冻结并原生回执去重；fork 父历史确有 pin 时沿用冻结引用与注入序号，早于注入点的 fork/其他 seeded/compaction 后的表现未验收。12k pin 预算外可列举冻结引用。已知终局恢复原生事件验证；未知安全废弃，持续存储/Core 故障尚非无损证明。
- 真实供应方最终编码、裁剪、流响应及真实模型理解/语义质量仍未验证；本地 llm/stream 观察不是供应商接收证明。Electron GUI、QQ 投递、其他插件外发、实际自动提醒未验收。不要宣称生产就绪，不自动合并 main。

## 真实模型质量下一步

主人先试用，Chat 帮分析实际记忆与日志（按主人主动提供，保护个人数据）。重点观察：同义表达是否复用、修订已有索引而非重复建；新重要事件与持续事件；弱信号能否主动察觉、带不确定性写入 DAG/小本本；后续证据或反例是否促使修订/关闭；有意义 DAG 连边而非流水账；新 Session 的真实召回与交流体验。可用示例「早餐前沿河散步」与复述「还是喜欢先走一圈再吃早饭」、未来校内说明会、两次会后去图书馆可能只是顺路（仅可选实验材料，不是强制正确答案）。先检验模型是否实际完整收到原话、成功结算，再评估认知质量，区分框架限制、工具易用性、基座能力和提示引导。不要继续凭空造机制，具体问题具体修。后续可与现有记忆对比控制变量。生产自动提醒与 QQ 等另议。

## 实际文件入口

- companion/scripts/host.mjs、trial-profile.mjs：试用启动和隔离配置。
- companion/adapter/index.mts、dialogue.mts、native-review.mts、native-pins.mts：原生接入。
- companion/core/cognition.py、graph.py、review.py、planned_execution.py、entries.py、store.py、main.py：独立业务、原话/图/批次与事务。
- companion/tests/verify-native.mjs、native-fixture.mts、core_test.py、inspect_db.py：验收、只读查看。
- 上游 DSH 安装版 0.2.1-rc.3，参照源码 deepseek-ai/deepseek-harness@1f81c047fc48fa190a683e469daa699857e9afe8。原生 Profile + Preset 是已确认方案。

接手时优先保持以上语义。主人目前没有要求下一步代码变更。
