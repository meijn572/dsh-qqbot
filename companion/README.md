# Companion 骨架

以 DSH 官方桌面客户端为交互入口。TypeScript 插件托管可独立运行的 Python Core。Core 的人格、记忆和可选业务拥有各自的策略与数据，Adapter 把宿主能力映射到 DSH。验证版本为 DSH Desktop **0.2.1-rc.3**、Node 22 和 Python 3.14。Python Core 使用标准库和 SQLite。

## 在隔离环境打开官方桌面客户端

在临时 Windows 用户或虚拟机中使用已安装的官方客户端。从 `companion/` 进入 PowerShell，准备一个新目录。已存在的 Desktop profile 会被拒绝。

```powershell
node scripts/prepare-desktop.mjs --data-dir .state --python 'D:/python/python.exe' --fixture
$env:DSH_HOME = (Resolve-Path '.state/dsh').Path
$env:DSH_AGENTS_HOME = (Resolve-Path '.state/agents').Path
& 'D:/ds_harness/DeepSeek Harness.exe'
```

- `--fixture` 启用本地确定性模型。输入 `TEST_FIRST I collect amber kites.` 观察回复。可再输入 `TEST_PERSONA Update persona.`、`TEST_NOTE Form a note.`，新建 Session 后输入 `TEST_NEXT amber kites`。输入 `TEST_CANCEL` 后用界面停止按钮核对中断呈现。退出 Desktop 后可用下方的 SQLite 检查脚本验收。测试环境遇到账号或更新要求时，保留隔离环境并记录该环节。
- 数据目录供一个测试实例使用。重启时在相同隔离环境中保留两个 DSH 环境变量，再打开官方客户端。启动器在该目录下生成 `dsh/profiles/desktop/package.json` 和 `cordis.patch.yml`，插件以 profile 内的绝对路径挂入 Cordis。
- 对非夹具试用，准备新目录时省略 `--fixture`，用 DSH 的正常模型配置流程。可用 `--activity-delay 60` 启用可选活动，默认关闭。

官方 Desktop 预留 `$DSH_HOME/profiles/desktop`。它通过私有 Node-mode Desktop Host 运行 Web composition，再把原生界面呈现到 Electron 窗口。安装包随附的 `dsh.cmd plugin --profile desktop` 可以在官方客户端退出后管理已初始化的 Desktop profile。启动产品入口用官方可执行文件。Electron 的用户数据和单实例锁独立于 DSH Home，Windows 包装版还会注册 `dsh:` 协议，因此使用临时 Windows 用户或虚拟机隔离桌面壳。 [官方版本说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.3/apps/desktop/README.md) · [官方 Cordis profile 说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.3/packages/boot/app-boot/README.md)

## 本地验证

```powershell
python -B tests/core_test.py -v
$env:COMPANION_TEST_DSH = 'D:/ds_harness'
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node tests/verify-native.mjs
```

原生验证使用隔离的 Web 宿主和官方安装包内的 Desktop Host，后者通过桌面壳同款 IPC 启停。所有请求和模型输出都来自夹具，需要本机回环连接。脚本覆盖普通对话、新 Session 和重启、人格工具、两种活动、取消、业务自动发起与工具发起的内部任务，以及额外测试模块收回结果。Desktop Host 验证不包含 Electron 窗口的输入和渲染。可用 `python -B tests/inspect_db.py .state/companion.sqlite3` 只读查看已停止的测试库。单独调试 Web 时可用 `scripts/host.mjs`，其运行目录会加单实例锁。

## 控制权和 IPC

- Personality 与 Memory 是平级领域。Personality 保存文本和 revision。Memory 保存原话、附件引用和独立的派生笔记，基于有限的近期范围按词重叠给出文本摘录。
- **Core** 静态组合业务模块。普通用户回合成功结束后，Adapter 报告一个通用事件 `host.dialogue_completed`。Core 在首次完成回合上自行准备一次近期原话笔记，可选模块另行决定是否发出延迟活动。没有前台工具调用也会触发内部笔记任务。之后仍可用 Core 描述的模型工具请求另一份笔记。两条路径都由 Core 选证据、准备 prompt 和处理结果。
- **Adapter** 读取 `host.describe` 的工具描述，只支持本轮用到的必填字符串参数和无参工具。调用转成 `host.tool_invoked`。Core 的回复可带 `runs`，每项有 `id`、`kind`、`prompt`、`delaySeconds`。Adapter 把 `followup` 转为原生排队，把 `internal` 转为受 guard 约束的独立 Session。内部工具全部拒绝，结果直接交回 Core。内部 Session 可在原生列表发现。
- `host.execution_finished` 按运行 ID 接受 `completed`、`failed`、`cancelled` 或 `submitted`。只有内部任务的 `completed` 带正文。follow-up 的 `submitted` 表示入原生 inbox，后续助手正文走对话观察链。延时使用 Cordis 生命周期计时器，重启后不补跑。配置可通过 Core 启动参数启停活动，Adapter 不需要业务名称或分支。
- UTF-8 JSON-lines 走 stdin/stdout，启动帧为 `{"ready":true,"version":2}`。请求为 `{"id":1,"method":"personality.get","params":{}}`，响应为 `{"id":1,"result":...,"runs":[]}` 或 `{"id":1,"error":"..."}`。可独立运行 `python -B core/main.py --database <新路径> --subject companion`。

## 对话时间和证据

用户输入取自 DSH 的 `agent/inbox/spliced`，以实际获准进入 inbox 的时间为发生时间。助手取 `assistant/message` 写入原生事件的时间，成功结束且原生 Session flush 后才保存正文。两个时间都来自 DSH 的 `Date.now()`，即 UTC Unix epoch 毫秒。助手的确认和 Core 的入库延迟不会改写这个值。Core 保存中性的 `occurred_at_ms`、`source_seq` 和 `source_index`。同一会话按 seq 和事件内序号可精确比较来源次序；跨会话按时间查看近期记录只是检索排序。取消轮保留用户原文，合成输入、工具、推理、内部内容和中断正文按来源及结算规则过滤。媒体的二进制由 DSH 保有，Core 保存获准进入 inbox 的引用。

派生笔记保存准备时的有序原话 ID 列表及 Core 生成保存时间。可通过 IPC `memory.note_evidence` 用 `task_id` 取回原始记录；模型提示用的是快照中每条的限长摘录。SQLite `user_version=2` 原位升级骨架 v1，旧发生时间、顺序和旧笔记证据保持 `NULL`，原文与原笔记保留。Core 拒绝陌生数据库。旧生产服务的主库也是 SQLite，参见 `service/server.py:62` 和 `service/memory_core.py:457–460`。

首版依赖实时 DSH 事件。异常退出期间的历史补录和自动恢复留待后续；本轮的真实宿主验证使用假模型。
