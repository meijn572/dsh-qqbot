# TASK

Task ID: REFACTOR-008 · Phase 5.3
Status: READY · IMPLEMENTATION AUTHORIZED (ISOLATED TRIAL PREPARATION)
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: Companion 专属干净试用环境

## 0. 目标与基线

- 实施分支：`refactor-008-phase5`，基线 `bb1a640cb0d65773450e19f5824805be26ce27fd`（Phase 5.2，SQLite v9）。
- Phase 5.2 主体架构验收通过；实际模型认知效果、供应商最终请求、插话极端竞态、fork/compaction 等仍待验证。此次不是生产放行。
- 主人希望直接在原生 DSH Web 聊天界面与 Companion 交流，但不希望其他插件、编程智能体的提示和工具干扰测试。
- 本轮交付目标：主人通过简单的启动命令打开一个专属的、可反复使用的本地聊天环境；能选择实际模型、设定初始人格、正常聊天、手动请求新增整理、查看原话/DAG/小本本/角色/整理结算。
- 不继续设计新的记忆机制，不新建聊天前端，不重构 Core/Adapter，不接 QQ，不加入正式自动提醒调度。不修改 main、旧环境或生产数据。

## 1. 原生 Profile + Agent Preset 隔离

使用安装包 DSH 0.2.1-rc.3 实际支持的原生配置，优先复用已有 `companion/scripts/host.mjs` 的启动和数据目录锁。建立专属 Profile（例如 companion）和默认 Companion Agent Preset。具体命名由工程龙按最小充分原则确定。

参考同版本上游 `1f81c047fc48fa190a683e469daa699857e9afe8`：
- `packages/boot/app-boot/src/profile.ts`：profile manifest 中有序 bundles 与 cordis.patch.yml 的组合，可使用独立命名 profile。
- `packages/bundle/base/cordis.patch.yml`、`packages/bundle/web-app/cordis.patch.yml` 及 Web bundle 的 presets：区分宿主服务、界面与 Agent 自有工具，Web 会在 preset 中重新启用若干能力。
- `packages/preset/agent-preset/README.md`：原生 preset 声明、registry 默认选择及 plugins。
- Phase 5.1 的空 plugins preset 已由真实宿主夹具运行过，但不证明继承的宿主工具全部消失。

要求：
1. 使用独立的新 DSH_HOME、DSH_AGENTS_HOME、SQLite、workspace 与 profile 配置。不读入旧会话、用户旧插件、旧记忆或旧 workspace 指令，不覆盖主人常用 DSH 的配置，不修改 DSH 安装包。保留测试数据目录以便重启后继续聊天；新建独立目录即可开展第二轮实验。只绑定本机 loopback。
2. 原生 Web UI、会话与持久化、模型路由/设置、工具 registry、事件、必要上下文管理等基础服务保留。可复用 dsh-base + dsh-web-app，按需覆盖不必要的配置；不要为了追求插件总数最少而拆掉必要宿主服务或再造 runtime。
3. 默认 Agent Preset 是面向陪伴的干净认知环境，默认加载 Companion 的人格、画像、原话、DAG、入口和 Review 工具。去除无关的模型侧编程/Shell、文件编辑、工作区指令与 skill、子代理、计划/任务工作流、其他记忆插件、无关开发者提示等；无关 web 搜索、额外活动模块也先关闭，避免干扰本次记忆实验。可保留经确认确有必要的基础能力，例如自动上下文压缩；时间等辅助能力如要保留，说明理由和实际入模内容。UI/基础服务存在不等于模型可以调用无关能力。
4. 移除 Web 默认 coding agent personaPrefix（不要替换成另一份冗长模板），使初始人格由用户设定，保留 Companion 已有简洁认知指导。检查实际 System Prompt、其他自动 User Context 和实际 tools schema；不能只检查 preset 文件或 Plugins 页面。正常与 Review 共用工具的设计不变，不另建 Review 专属 Agent。
5. 不要求所有 DSH 原生插件都从宿主移除；如果全局工具/提示仍被继承，优先通过原生 profile/preset 配置和最小现有接缝清理。报告实际残留及原因，不为清理无关工具而修改上游 DSH 或建第二套 Agent Loop。

## 2. 主人可以直接使用的启动方式

- 新增或扩展一个简单 Windows/PowerShell 启动入口，复用现有 launcher；明确开启 `enableNativeReview` 及 global pin 上下文，正常启动必须不用 fixture，不走确定性假模型。仅为此专属试用环境启用，普通/生产启动默认关闭仍保留。
- 提供完整可复制的命令：从正确的 checkout/工作目录开始，给定 DSH 安装路径、Python、独立数据目录、初始 persona（支持中文，避免路径/引号问题），打开浏览器或打印本机访问地址；提供关闭、再次启动和创建新测试数据目录的说明。初始人格只初始化一次，重启不得覆盖自主修订。可选初始画像，默认空。无需主人手改大量 YAML。
- 使用 DSH 正常模型配置入口或已支持的合法模型路由，允许主人自己选择/配置真实模型。凭据留本地，不将 API key、账号 token、登录态、个人试用原话或实际记忆内容写进 GitHub/TASK/RESULT，不自动复制旧账号凭据或继承旧配置。确认配置和凭据是否需要主人手动完成。
- 暂不启用自动定时整理/长期回顾；通过已有 `review_choose` 由正常可信回合选择 start/defer，给主人一个明确可操作的手动整理方法，例如自然语言要求「整理一下近期经历」，展示是否真的进入 R 和是否结算。不要把每次聊天都变成强制整理。
- Review 超时与模型正常推理预算可配置；检查默认 60 秒是否适合真实长批次，不直接把夹具的短超时当产品默认。说明试用约束，避免无界自动重试或连续消耗模型额度。
- 提供最简单的只读记忆查看方法，优先复用 `tests/inspect_db.py` 或现有只读接口，可看到原话、DAG 节点/边、证据、角色、开放/关闭入口、global pin、cursor、最近 Review 状态。不要求新管理 UI。能区别「已暂存」「已提交」「已失败」，避免把原话/索引误解为已整理。检查方法不要让测试模型替自己评估，也不修改数据库。

## 3. 放行前的少量收尾

Phase 5.2 已实现正式同 Session Review，继续复用。仅修复妨碍隔离试用的问题，不为极端规模扩展架构：

- steer：优先验证在实际原生输入入口、认领前改为 queue 的接缝。不能可靠做到时，试用配置明确只使用 queue，确认 UI/入口实际约束或清楚提示主人整理期间不插话；不可把当前 pre-step 补排声称为已证明崩溃无损，不为此更换 DSH。若正常试用路径仍可能吞消息，应报告阻塞而非放行。
- global pin：超过当前预算时已有 omitted 数，但模型不知省略节点在哪里。补最小只读枚举/导航方式（最好复用冻结快照引用），让模型可找到剩余索引，不静默截断、不自动摘要或添加选择算法。fork 保留原生继承语义时，应使实际冻结记录和模型所见一致；早于注入点的 fork/compaction 若尚无可靠原生接缝，明确限制并暂不将这类行为列为验收通过。不要为 fork 另造会话管理。
- 确认 clean preset 下的材料分片在实际模型请求边界没有被 DSH tool-result pruner/spill 等机制截断（上游默认 pruner 阈值 8192 字符，而材料 payload 及 JSON 包装可能更长）。必要时通过现有分片预算或原生配置做最小修正，保留常规上下文管理和完整交付检查。模型可通过实际工具描述正确理解读片、offset、证据视图与确认，不把假模型预知的参数当成真实模型能发现的能力。
- 保留现有 Core 事务、可信终局、恢复、角色及原话边界。不要为了试用解除保护。若本轮发现足以阻塞普通聊天/整理的可靠性问题，报告实际复现和最小修复。

## 4. 验收与真实模型试用边界

先使用同一套专属 Profile 和 Preset、实际 Web Host 及确定性 adapter 验证：
- 独立配置和数据目录；默认创建的 Session 确实选择 Companion Preset。
- 核对实际模型请求的完整 System Prompt/合成上下文及工具名列表，没有默认 coding persona 或无关模型能力。列出保留工具与必要理由。
- 正常聊天 A→同 Session Review→B、真实原话捕获、固定批次完成、至少一项记忆与入口写入、下轮携带入口、创建新 Session 读全局持续事件和最新角色。验证失败不推进 cursor、重启继续使用原数据、只读查看结果。
- 运行相关 Phase 1–5.2 回归，核对启动器对普通环境的默认行为未改变。测试可以使用 fixture 注入确定性模型，但不能将 fixture 特殊的 prompt/tool 行为混入用户实际试用配置。
- 如可安全启动无 fixture 的真实配置至本地 Web 就绪，不发送模型请求，确认浏览器入口、设置/模型选择方式及非夹具启动路径；如果环境限制无法验证，明确记录。

**本轮授权的是试用环境准备和隔离验收，不授权工程龙自行发送付费/真实模型请求。** 不使用主人现有账号额度或生产对话。真实供应方最终请求编码/裁剪、实际认知能力、真实 Electron/QQ 仍待主人后续主动试用或另行批准。交付时区分「真实配置能够启动」「确定性模型闭环通过」「真实模型已验证」三件事。

建议给出简短试用顺序：先用少量控制变量对话观察复用索引、潜在线索、小本本跨批次、证据/反例及 DAG；再自然日常聊天。不把预设正确答案或测试提示灌入 Companion 的常驻人格，也不自动替主人制造记忆。

## 5. 交付与停止点

代码仅提交到 `refactor-008-phase5`。在 `agent-handoff/RESULT.md` 追加「REFACTOR-008 · Phase 5.3 专属试用环境」，包含提交 SHA、实际 profile/preset 组成、实际请求工具清单及提示词检查、测试结果、残留限制和最重要的**主人可直接复制的启动命令、浏览器入口、模型配置与手动整理/查看记忆步骤**。更新 Companion README 的过期版本、启动和 Phase 5 说明，便于以后复用。仅文档/脚本中给出示例占位符，不上传真实凭据或试用数据。

完成后停止，等待 Chat 与主人审查；不要修改 TASK、main、旧环境、生产库或启动正式 QQ 服务。不另行开始认知设计或生产部署。
