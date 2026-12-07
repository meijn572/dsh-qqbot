# RESULT

Task ID: REFACTOR-004  
Status: COMPLETED  
Type: 骨架针对性修正与官方桌面集成验证

## 交付与基线

开发分支 **`companion-control-desktop`**，提交 `a48c595c8d9eaba99c01aec799b0c736103f6f5c`。远程直接以任务给定的 `a57bcceadc30610fb019779714f611bb825757b8` 为父提交。17 个变更文件都在 `companion/`。本机在已有隔离目录 `refactor-003/` 的同名派生分支提交 `d4b879dc4f00bc320c441c950845d82a7dd4d2ab`。本机前一轮提交与给定远程基线的 Git tree 相同，本轮远程与本机代码树也逐字节相同，tree 为 `2e1a6859514dc837e712f0c8f40078d87afa2592`。本地工作树干净。 [开发提交](https://github.com/meijn572/dsh-qqbot/commit/a48c595c8d9eaba99c01aec799b0c736103f6f5c) · [目录与说明](https://github.com/meijn572/dsh-qqbot/tree/companion-control-desktop/companion)

## Core 对业务执行的控制权

1. Adapter 在合格的用户对话成功结束后发送通用 `host.dialogue_completed`。Core 静态组合业务模块，模块决定启动条件、提示词、快照与回写。在本轮策略里，Core 每次启动可在第一个完成的普通回合自动请求一次 recall note；可选活动模块另外决定是否发出一次延时邀请。普通回合触发点不带业务名。 [Core 入口](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/main.py#L42) · [笔记模块](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/review.py#L19) · [活动模块](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/activity.py#L12)
2. Core 在响应中发 `runs`，每项通过 `id` 成对。Adapter 复用 Cordis 计时器、DSH 原生 `followup` 与受全工具 guard 约束的独立 Session，随后回传 `host.execution_finished`。内部任务回传结算和正文，前台 `followup` 回执明确只表示入队，完成助手正文仍由原生事件路径采集。内存中的运行 ID 仅服务于本次调用和生命周期。 [Adapter 能力映射](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/index.mts#L86) · [执行契约](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/execution.py)
3. 模型工具保留。Adapter 通过 `host.describe` 获取工具描述，以 `host.tool_invoked` 分派，不再点名活动、人格更新或笔记工具。通用注册只支持目前用到的无参和必填字符串。人格、记忆的 DSH 上下文挂接和原生作用域仍由 Adapter 拥有。测试在真实 Desktop Host 中仅换用 Core 的测试组合入口，新增模块无需前台工具调用，得到 `status=completed` 和 `TEST_MODULE_RECEIPT`，原话表没有内部结果。 [测试组合入口](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/extra_core.py) · [Desktop Host 断言](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs#L221)

## 原始时间与派生证据

- DSH 0.2.1-rc.3 的安装包 `dsh-session/lib/index.js:1517–1531` 在追加原生事件时给出递增 `seq` 和 `time: Date.now()`。用户记录取 `agent/inbox/spliced` 的实际受理时刻及其中的位置。助手取 `assistant/message` 的原始事件时刻，回合成功、DSH 确认 flush 后才写 Core。字段为 `occurred_at_ms`（UTC Unix epoch 整数毫秒）、`source_seq`、`source_index`。同一会话以 seq/index 区分来源次序；跨会话按时间看近期记录仅用于检索，同毫秒排序不代表实际全局顺序。 [Adapter 原生事件转换](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/adapter/dialogue.mts#L77)
- 重试沿用已有事件键。相同载荷的重复写入保留第一次的原生时间和位置；相同 ID 的文本冲突仍拒绝覆盖。Python 测试用倒序写入、同一原生批次的两条输入及重提验证时间、排序和去重。原生宿主测试把两条实际 DSH 事件的时间和序号逐项与 SQLite 对照。 
- 笔记存准备时的有序原话 ID 列表 `evidence_ids`，通过 `memory.note_evidence` 能从同主体的原话表恢复完整记录。输入模型的是这些记录的限长摘录。测试在准备后插入新原话，验证它不进入已准备的证据，重启后依然能按原始 ID 取回准确文本。`generated_at_ms` 表示 Core 接收并写入笔记的时间。 [记忆的证据实现](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/domains.py#L173)
- SQLite 骨架库原位升级到 v2。旧原话和笔记完整保留；旧事件发生时间和来源位置、旧笔记的证据和保存时间保持 `NULL`。测试使用 v1 夹具验证升级。老生产库没有参与。 [迁移](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/core/store.py#L21) · [乱序和升级测试](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/core_test.py#L87)

## 官方桌面集成

DSH Desktop **0.2.1-rc.3**（安装包构建 `be72761ee1a6736ebcdf4f3739363b083ae53c98`）保留 `$DSH_HOME/profiles/desktop`。官方 Electron 壳启动 Node-mode Desktop Host，后者使用该 profile 运行 Web composition。官方随包 CLI 的 `dsh.cmd plugin --profile desktop` 用于 Desktop 已初始化且完全退出时的插件管理。源码插件通过隔离 profile 的 `cordis.patch.yml` 绝对路径插入。产品接入说明使用官方 exe，直接访问 ASAR 内部路径只用于测试宿主。 [官方 Desktop 文档](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.3/apps/desktop/README.md) · [官方 Profile/Cordis 文档](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.3/packages/boot/app-boot/README.md) · [准备脚本](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/scripts/prepare-desktop.mjs)

**宿主协议实测。** 部署相同 Adapter 到临时 `profiles/desktop`，启动安装包内 Electron 壳实际调用的 Desktop Host，收到原生 IPC `ready`，经其认证 Web Session RPC 验证输入、含人格和记忆的请求、跨会话状态、写入、取消和额外模块。关闭时发送 Desktop IPC `shutdown`，收到 `shutdown-complete`，测试记录的模拟夹具组合所用 Core PID 已退出。桌面准备 CLI 也实测可生成配置并拒绝覆盖已有 profile。

**桌面窗口未实测。** 本机测试结束后仍有一条现存 DeepSeek Harness 进程。当前安装包的 Electron 壳先申请单实例锁（`lib/main.js:7658–7664,13184`），读取独立于 DSH Home 的 Electron `userData`（`12043`），包装版在本机注册 `dsh:` 协议（`13055`）。仅隔离 DSH Home 无法证明启动第二个图形壳会与现有实例、桌面设置和协议注册隔离。本轮保留宿主限制；请在隔离 Windows 用户或虚拟机中按 README 准备临时 profile，再用官方窗口核对输入框、回复呈现和中断文本。 [Electron 用户数据和单实例文档](https://www.electronjs.org/docs/latest/api/app) · [隔离桌面复现步骤](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/README.md#在隔离环境打开官方桌面客户端)

## 回归和复现

| 闭环 | 结果 |
| --- | --- |
| 普通对话 | 原生协议提交、实际请求保有人格和记忆、文本与成功助手表达入库；取消保留用户原话，原生历史中的中断残片不进入 Core。 |
| 主体连续性 | 人格工具更新到 revision 2，新 Session 和正常重启后继续读取并写入。 |
| 自主活动 | 原生 `followup` 的有正文与无正文均完成；配置关闭活动后，普通对话与自动笔记仍完成。 |
| 内部任务 | 首轮在前台还没有工具调用时自动保存笔记，之后模型工具也能请求另一笔。独立 Session 的实际工具尝试被 guard 拒绝，内部数据和结果不漏入原话。 |

在 `companion/` 中执行 `python -B tests/core_test.py -v`（**5 项通过**）和 `node tests/verify-native.mjs`（**4 个宿主场景通过**）。本机为 Node 22.14.0、Python 3.14.5。场景证据为：普通 Web 测试 **10 条原话、2 条笔记、2 个原生时间和序号匹配**；关闭活动后的重启 **13 条原话、revision 2，原生图片入站通过**；静默活动 **2 条普通原话、活动正文 0**；Desktop Host **7 条原话、额外模块收执、Core 已退出**。均为合成数据，真实模型调用为零。未验证桌面渲染、真实模型表现和异常重启后的历史补录。 [验证脚本](https://github.com/meijn572/dsh-qqbot/blob/a48c595c8d9eaba99c01aec799b0c736103f6f5c/companion/tests/verify-native.mjs)
