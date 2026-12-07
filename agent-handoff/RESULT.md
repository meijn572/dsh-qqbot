# RESULT

Task ID: REFACTOR-002  
Status: COMPLETED  
Type: DSH 原生能力最小实验

## 结论

DSH 0.2.1-rc.3 的原生运行能力足以支撑第一阶段。隔离 Web 宿主实测跑通了人格与记忆注入、原生工具、请求与回合关联、一次性调度、带产出与无正文两种唤醒、独立 Session 和 caller 子 Agent，以及托管 Python 进程。证据来自真实 DSH 宿主与本地确定性假模型。浏览器渲染受当前 Windows 环境阻塞，需要补一轮真正的输入框、消息呈现和取消体验验证。

本轮最值得带回骨架的区分有两个。**回合完成与用户看到消息是不同的证据。** 取消后本机仍有带 `interrupted: true` 的 assistant 正文记录。**caller 结果与工具主动通信也有各自的权限。** caller 模式下结算没有唤醒父回合，但子 Agent 仍可看见 `send_message`，实测加作用域 guard 后才拒绝尝试的发送。

## 环境与复现

- Windows，启动本机安装的 DeepSeek Harness Desktop CLI 和随附 Web composition，`dsh --version` 返回 **0.2.1-rc.3**。外围驱动为 Node 22.14.0，模拟 Core 为 Python 3.14.5。 [官方版本](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.2.1-rc.3) · [事件文档](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.3/docs/user/develop/framework/events.md)
- 驱动为每次运行创建独立 `DSH_HOME`、`DSH_AGENTS_HOME`、Web profile、空工作目录和临时浏览器目录。Web 宿主只监听随机的 `127.0.0.1` 端口，驱动通过该宿主自己的临时启动 URL 完成标准认证。最小 TS 插件通过 `ctx.llm.registerAdapter` 提供确定性 mock，在 LLM Adapter 边界观察真实宿主组装的请求及工具列表。真实模型调用为 **0**，输入和 Core 状态均为本轮合成数据。
- 可复现代码保存在本次 Codex 工作区的 `refactor-002-experiment/`。运行 `node refactor-002-experiment/run.mjs`，查看 `CHECK`、`LAB` 和进程退出记录。默认使用本机 DSH、Python 和 Edge 安装路径，必要时设置 `HANDOFF_DSH_INSTALL`、`HANDOFF_LAB_PYTHON`、`HANDOFF_AUDIT_BROWSER`。`probe.mts` 为实验插件，`mock_core.py` 和 `python-lifecycle.mts` 为进程夹具。摘要与原生事件保存在本地 `evidence.log`。运行末尾宿主正常卸载，模拟 Core 正常结束，临时 profile、认证材料和浏览器目录已清理，代码及无凭据日志保留。
- **浏览器验证边界。** Chrome 未成功提供可用的页面驱动。Edge 浏览器级 DevTools 可以回应，页面级 `Runtime.evaluate` 超时。同环境单独启动 Edge 观察到了 Windows `CreateAppContainerProfile` 错误。实验保留浏览器沙箱，随后从 **同一个原生 Web 宿主** 的认证 RPC 提交合成输入、读取 Session 历史及列表。本文把这一段标为宿主／Web 协议实测，浏览器输入框和绘制结果仍待验证。

## 按编号报告

| 编号 / 问题 | 实验方法 | 实际观测与证据 | 状态 | 对骨架的影响 |
| --- | --- | --- | --- | --- |
| 1. 人格、动态记忆及换 Session | 用 `systemPrompt.section/context` 同名全局和 Agent 注册，从同一个内存 Core 读取主体 CASTOR。换 revision 后在 A、全新 B 和内部兼容组分别运行。 | 假模型收到真实组装的请求。A 第一次得到 `TARGET/R1`，刷新后人格和记忆均变为 `TARGET/R2`。新 B 没有 A 的历史，得到 `GLOBAL/R2` 且主体仍为 CASTOR。独立与 caller 请求各收到专用 scope 的同主体人格和记忆。记忆文本在 Session 可见为 `source.kind=runtime-context`，人格以 system 内容进入模型。 | **PASS** | 主体状态可由 Core 以主体 ID 提供，Session 负责 Harness 历史。Adapter 可用原生 scoped provider 挂接，异步检索、刷新延迟和多主体隔离留给实际实现。 |
| 2. 原生用户输入、助手输出与捕获 | 通过 Web `session/prompt` 送假消息，按 `agent/inbox/claimed` 的 message ID、rpcId 和 turn 关联 `session/event`，记录片段类别与取消原因。 | RPC 用户输入同时有 `kind=user` 和 `rpcId`，调度为 `schedule`。插件合成的直接输入和 caller 初始任务有 `kind=user` 但无 rpcId，time-context、skill-catalog、runtime-context 同样能占 `user/message` 事件。已完成回合含 reasoning/text、工具步可只有 tool-call，取消回合实存 interrupted 文本。假 Core 只接收配置为对话的 Web 原文和合格助手文本，保留了取消轮的用户输入，过滤了 reasoning、工具、合成唤醒输入和中断输出。 | **PASS 宿主与协议**，**BLOCKED 浏览器键入** | 实际来源由已知入口、角色、原生关联与运行意图共同判定。以用户消息类型或正文关键词当过滤条件都会误判。已按发送但还没被模型领取的用户输入是否入账，需明确产品语义。 |
| 3. Scoped 工具与 Core 交互 | A 的 Agent scope 注册 `audit_core_read`，B 不注册。假模型用原生 tool-call 调用，读取 mock Core 的主体及 revision。 | A 的模型工具列表含该工具，B 和独立内部任务不含。正常轮和静默轮各调用一次，产生原生 `tool/result`，正常轮继续生成正式文本，Core 原文记录没有工具日志。 | **PASS** | Adapter 注册工具和做 scope 检查，Core 实现语义，工具事件与有效对话采用不同写入路径。 |
| 4. 原生 UI 上“已表达”的证据 | 观察 `session/event` 和完成事件，flush 后用前端所用的 `session/projections` 和 `session/page` 读历史。尝试在真实浏览器核对呈现。 | `sessions.flush=true` 后，`session/page` 返回 93 个历史记录，包含正常正文、带中断标记的正文（seq 57）、主动正文（seq 73）、工具块及静默轮的空块（seq 86）。本地 `evidence.log` 第 143 行有完整摘要。 浏览器渲染没有通过。服务端可以证明发布到原生可取的会话记录，渲染、焦点与用户已读需要不同证据。 | **PASS 原生历史**，**BLOCKED 界面呈现** | 原生入口先以明确的对话 Session、成功结算、可显示的文本为保存候选。中断片段与正在流出的文本是否算真实表达，先完成界面对照再定。第一阶段无需 QQ 式投递账本。 |
| 5. 插件主动执行及原生调度 | 对已有 Session 用 `agent.followup`，以及通过 `ctx.schedule.create` 安排单次一秒提醒。 | 都在无新 Web 用户输入时跑了模型并完成。直接实验产生 `kind=user` 且无 rpcId，调度产生 `kind=schedule` 与原生 message ID。唤醒的可见产出作为目标 Session 的 assistant 文本，完成由对应 `turn/end` 确认。 | **PASS** | 复用原生 followup 和 scheduler。Adapter 需要给直接发起的活动保留显式来源或运行意图，避免把合成输入当用户原话。 |
| 6. 可表达也可静默 | 用两个同样走原生调度的 fixture。正常轮返回正文，静默轮实际调用 scoped 工具，终止时不给正文。用源和块类型断言。 | `LAB_WAKE` 完成且产出 `LAB_REPLY_WAKE`。`LAB_SILENT` 完成并有 tool result，文本条数为 0。fixture 标签只选择预设 mock 行为，消息采集不解析标签或约定回复 SKIP。 | **PASS 两种原生结果** | “可以不说”可使用原生无正文结算。若业务要求硬性静默，应选内部 Session/子 Agent 及发送约束。实验没有证明前台调度具备“强制隐藏正文”的原生开关，也未验证真实模型自然选择沉默的质量。 |
| 7. 独立 Session 与 caller 子 Agent | 薄插件创建独立 Session，比较 `startActivation({delivery:"caller"})` 的 spawn、fork、spawn 加显式上下文。另使 caller 尝试原生 `send_message`，为它加 scoped guard。 | 两类都收到指定人格和记忆并返回结果。独立和 spawn 需要显式传入近期材料，fork 自动带入父会话中的 `LAB_NEAR_CONTEXT`。三个 caller 的普通结算都没有增加父回合。真实工具尝试被 guard 拒绝，父回合仍为 0。内部运行被 Core fixture 排除。 `session/list` 仍能列出已结束的独立 Session，caller 子 Session 的 `origin=subagent`。本地 `evidence.log` 第 96–144 行覆盖对照；原生列表可发现性与父对话是否受影响是两回事。 | **PASS 结果与对话流隔离** | 首选独立 Session 或 caller spawn 配最小授权上下文，按任务决定是否需要 fork。caller 本身不代替工具限制；如果要求内部历史从界面目录也隐藏，需补独立验证。主会话内执行对照 **NOT RUN**。 |
| 8. 队列、关联和取消 | `LAB_SLOW` 尚执行时提交第二个请求，按 rpcId 匹配 claim 与 turn。额外在假模型给出一段文本后调用 `session/cancel`。 | 两个独立 rpcId 各关联到 turn 3 与 4，依序完成。取消对应 turn 5 记录 `aborted`，保留一条 interrupted assistant 文本。观测点为真实 RPC、claimed 与原生结算。 | **PASS** | 可以替换上一轮按 seq 基线等待任意结束的做法。跨重连恢复与并发幂等按任务边界 **NOT RUN**。 |
| 9. TS 托管模拟 Python Core | Cordis 子插件用 `ctx.subprocess.spawn` 启动 mock，人为正常停止、异常退出后再次启动，最后创建一名短期后代并卸载。 | 已收到 READY、完成 stdin/stdout 往返。正常退出码 0、`waitForExit=true`。异常退出码 17，收到退出并显式拉起的新进程再次 READY。卸载前后代 PID 存在，卸载后父和后代的 PID 检查均为 absent。 | **PASS 本机路径** | 原生受管与 effect 足够做最小托管。Host 被强杀、自动恢复/退避和其他 Windows 安全策略下的进程树行为 **NOT RUN**。 |
| 10. 独立与托管 Core 的边界 | 启动同一 Python fixture 的独立进程，停止 DSH 宿主后再 ping。与编号 9 的托管路径比较。 | DSH 插件完成正常卸载及退出，独立 core 回应 `LAB_AFTER_HOST`，随后独立退出码 0。托管路径需维护 READY、退出和卸载三个生命周期面，独立路径需外部启动者及独立连接。 | **PASS 最小对照** | 本轮可用最轻进程内 mock 固化数据语义。独立 Core 便于 Host 重启时维护主体状态，TS 托管便于一键起停。等需要持久化或独立运行时选边界，暂无定案。 |

## 骨架建议与待决事项

**直接复用 DSH** 的原生会话、Session 历史、队列和取消、请求/工具事件、scoped prompt 与工具、一次性调度及独立/caller 运行。托管 Core 时可用 Cordis effect 和受管子进程。 [版本化架构文档](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.3/docs/architecture.md)

**Adapter 的最小职责**是标记哪些 Session 属于哪一主体及表面，挂接原生作用域，按 request/message/turn 对应原生输入和产出，分辨真实用户、合成活动和内部运行，并执行内部外发限制。**Core 的最小职责**是保存主体状态和真实对话原文，以可重试身份避免重复写入，独立处理记忆和人格业务规则。本轮的 Core 是内存夹具，持久化与去重策略还没有实现。

| 未来闭环 | 先实现的最小链路 |
| --- | --- |
| 普通对话 | 原生 Web 输入进入 DSH，Adapter 关联合格的入站和完成文本，Core 按事件身份持久化原文。 |
| 跨 Session 主体连续性 | 新 Session 绑定同一个主体，scoped provider 从 Core 取最新人格和记忆，旧 Session 仍由 DSH 管理。 |
| 可选主动唤醒 | 业务策略批准活动后，一次性原生 reminder 或有标识的 followup 触发，能结束且没有正文，有正文时走原生对话表面。 |
| 内部任务 | 用 caller spawn 或独立 Session，显式传入必要的近期材料及主体状态。结果返回调用方，限制外发工具并排除原话采集。 |

**优先补的验证**是用临时 Web profile 在能够运行浏览器渲染的环境中实点输入框，核对普通文本、调度提醒、工具展示和取消残片；据此确定何时把助手内容认作“有效对话原文”。同时决定“内部任务隔离”是否包含原生列表／子代理面板可发现性。具备这两个决定后就能按上述最短链路开骨架，真实模型的静默选择、复杂重连和进程强杀可各自做针对性实验。
