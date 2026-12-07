# Companion 骨架

DSH 原生 Web 界面负责交互和运行。TS 插件托管独立的 Python Companion Core，Core 负责主体人格、原始对话和派生记忆。配套验证用 DSH Desktop **0.2.1-rc.3**、Node 22 和 Python 3.14。Python Core 使用标准库。

## 在 Windows 运行

从 `companion/` 目录在 PowerShell 运行。将安装和 Python 路径换成你自己的，`--data-dir` 选择一个空目录或以前由本启动器初始化的目录。

```powershell
node scripts/host.mjs --install 'D:/ds_harness' --python 'D:/python/python.exe' --data-dir .state
```

启动器用 DSH 正常的浏览器认证打开本机 Web 界面。这个 profile 使用新的 DSH 配置，你可以在里面选择模型。首次打开要使用真实模型时，按 DSH 自己的设置流程配置。使用下方验证命令可在完全合成的模型和数据上运行。

- 用普通消息和伴侣对话，同一数据目录下的新 Session 会读取同一个主体。
- 要更新人格，可以在对话中明确要求使用 `companion_update_personality` 保存完整的新设定。重启时保留现有 revision，初始人格只用于首次创建主体。可用 `--persona` 指定初始值。
- 可以请模型调用 `companion_make_recall_note`。Core 从近期原话准备任务，独立 Agent 生成摘要，Core 将结果保存为派生记忆。
- 唤醒模块默认关闭。启动时加 `--activity-delay 60` 可启用。宿主观察到本次启动后首个完成的用户轮之后，给对应 Session 安排一次活动机会。Agent 可以结束而没有正文。省略该参数即可停用。
- 在启动终端按 Ctrl+C 停止。使用同一个 `--data-dir` 再启动时，宿主历史和 Companion 数据都会保留。每个数据目录只允许一个启动器实例。异常退出留下锁文件时，先确认对应宿主与 Core 均已退出，再删除该目录下的 `.companion-host.lock`。

## 验证

```powershell
python -B tests/core_test.py -v
$env:COMPANION_TEST_DSH = 'D:/ds_harness'
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node tests/verify-native.mjs
```

独立 Python 测试覆盖人格和原话持久化、原文保真与重复事件、派生记忆、唤醒开关以及拒绝陌生数据库。宿主测试新建临时 profile，经原生 Web Session RPC 提交合成请求，使用确定性 LLM 插件观察实际模型请求和原生事件，最后查询新建 SQLite 数据库。测试需要本机回环连接。它覆盖普通对话、两个 Session、人格工具、主从进程重启、两种唤醒结算、取消、内部任务结果及禁止工具。浏览器绘制和真实模型表达质量需要另行验证。

## 边界与数据契约

- **Personality** 管为每个主体保存的正文和 revision。DSH Adapter 把当前值作为 system prompt section 提供给模型。由人格工具更新后，后续模型步骤读取新 revision。
- **Memory** 管有效对话及 recall note。原话按主体与稳定事件键保存原样。图片及文件记录所附的身份和名称，二进制原件由 DSH 管。检索从最近 128 条原话和 32 条 note 中选取四条，按关键词和中文二元词组重叠排序。模型只收到有限长度的文本摘录。note 是单独的派生数据，采集原话时没有重要性打分。
- **DSH Adapter** 在原生 `agent/inbox/inserted` 观察带 Web RPC 身份的用户输入，用户键用 Session ID 和请求 ID。它在 `agent/inbox/claimed` 记下所属回合。完成的正常轮或被本插件登记的活动轮，其 append assistant 文本在 `sessions.flush` 成功后按 Session ID 和事件 seq 记录。合成提示、工具、推理、内部任务、取消残片由不同来源或结算规则排除。服务端可取的会话记录和界面实际呈现各有独立语义。
- **活动**只有一个可选业务模块。Core 提供活动机会与延时。Adapter 使用 Cordis 生命周期计时器和 DSH 原生 `followup`，原生队列处理正在运行的回合。该一次性机会随宿主生命周期，不跨重启补跑。
- **内部任务**由 Core 准备对话快照、核对任务身份并保存结果。Adapter 使用 DSH 独立 Session 运行，结果返回 Core，全工具 guard 生效。前台工具只回报保存状态。内部 Session 仍可出现在 DSH 原生列表。

Core 的 UTF-8 JSON-lines 传输使用 stdin/stdout。启动时发 `{"ready":true,"version":1}`，请求包为 `{"id":1,"method":"personality.get","params":{}}`，响应带同一 ID 和 `result` 或 `error`。操作范围限于人格读写、原话记录与检索、准备和完成 recall note，以及可选活动机会。Core 只理解主体、对话、事件键、角色和文本。可单独运行 `python -B core/main.py --database <新路径> --subject companion`。

SQLite 沿用旧核心服务使用的数据库技术。旧仓库 `service/server.py:62` 将 `memories.db` 设为主库，`service/memory_core.py:457–460` 直接以 `sqlite3.connect` 打开。新库由版本和应用 ID 标识，使用 `personality`、`dialogue`、`recall_note` 三表。陌生数据库会被拒绝。

首版依赖实时 DSH 事件，故障窗口内丢失的事件暂未回补。Core 掉线和请求错误会显示诊断，宿主重启可重新初始化连接。持久化原话、去重键与旧提炼逻辑分离；正式迁移、长期后台调度及 UI 呈现语义需要各自验收。
