# RESULT

Task ID: REFACTOR-003  
Status: COMPLETED  
Type: 最小骨架设计、实现与闭环验证

## 交付

- 开发分支 `companion-skeleton`，远程提交 `a57bcceadc30610fb019779714f611bb825757b8`，代码在 `companion/`。基线为 `main` 提交 `5c03739776a9452540a8c60876b880abfd0cb6db`。开发提交新增 `companion/` 下的源码、测试和说明，另给根 Git 忽略规则增加该目录。 [开发分支](https://github.com/meijn572/dsh-qqbot/tree/companion-skeleton/companion) · [提交](https://github.com/meijn572/dsh-qqbot/commit/a57bcceadc30610fb019779714f611bb825757b8) · [启动与契约](https://github.com/meijn572/dsh-qqbot/blob/a57bcceadc30610fb019779714f611bb825757b8/companion/README.md)
- 本地隔离目录为本次 Codex 工作区下的 `refactor-003/`，本地分支同名，本地提交 `446ef42f54f5b70f6675bbb706f653221a3d772c`。GitHub 生成的远程提交和本地提交均使用 Git tree `92fe50ea63063df2f606ec44cf7667a062e643b9`。开发目录工作树干净，临时测试 profile、数据和受管进程已清理。

## 实际架构

- **Python Core** 使用标准库，以 UTF-8 JSON-lines 暴露领域操作，可以独立运行。Personality 保存主体正文和 revision。Memory 保存原始文本、所附文件/图片的引用与派生 recall note。原文按主体和稳定事件键幂等写入，同一键对应不同数据时拒绝覆盖。检索在有限的近期数据内按词重叠排序，原文写入路径没有惊讶度、重要性或模型门控。派生笔记单独存储。
- **TypeScript Adapter** 由原生 DSH profile 加载，用 Cordis 生命周期托管 Core 子进程。人格进入原生 system section，记忆查询挂在 pre-step 与原生 runtime context 上。认证 Web 用户消息在 inbox 接收时保存，键为 Session ID 加原生 rpcId。助手正文在合格回合完成且 DSH 确认 Session flush 后保存，键为 Session ID 加事件 seq。Adapter 以原生角色、来源、claim 归属和结算状态过滤，正文无 SKIP 等协议。
- **原生运行** 使用 DSH 自己的 Session、工具、排队、完成和取消。可选活动模块由 Core 发放一次机会，用 Cordis 的生命周期计时器和 DSH `followup`。内部笔记任务由 Core 形成并校验快照，Adapter 用独立 DSH Session 执行，结果直接交回 Core。该类 Session 的工具 guard 适用于创建和恢复，父会话只收到前台工具的保存状态。独立 Session 可在 DSH 列表发现。
- **SQLite 依据**是旧核心服务将 `memories.db` 设置为主库，并通过 Python `sqlite3.connect` 打开。本骨架采用同一存储技术，使用自己的三张表、应用 ID 和 schema 版本。启动器要求空目录或由它创建的数据目录，Core 另行识别并拒绝陌生数据库。 [旧服务主库](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/server.py#L62) · [旧 SQLite 连接](https://github.com/meijn572/dsh-qqbot/blob/5c03739776a9452540a8c60876b880abfd0cb6db/service/memory_core.py#L457-L467)

## 验收与证据

| 项目 | 实际结果 | 验证层级 |
| --- | --- | --- |
| 1. 普通对话与 Core 工具 | 原生 `session/prompt` 提交后，实际可观察的模型请求收到人格。以同一请求身份重提，原话仍只有一条。SQLite 保存用户消息与正常回复。人格工具把 revision 改为 2。取消轮的用户输入被保存，原生 history 中有带中断标记的残片，但 SQLite 原话没有该残片、推理和工具日志。 | 真实 DSH Web 宿主 + 确定性 LLM mock |
| 2. 主体连续性 | 新 Session 的模型请求取得版本 2 的人格和前一 Session 的“amber kites”记忆，当前输入自身从召回中排除。正常关闭宿主和 Core 后用同一隔离目录重启，版本 2、记忆和唯一派生笔记仍在，新一轮可继续写入。 | 独立 Core 重启测试 + 真实宿主／Core 重启 |
| 3. 可选自主活动 | 第一次启用时，原生追加回合给出 `ACTIVITY_EXPRESSION`，Core 保存一次助手正文并排除活动输入。另一套临时数据中，原生回合成功完成且没有正文，原话表仅有之前的一对正常消息。原数据库重启时关闭模块，普通对话继续正常，观测窗口内没有活动回合。 | 真实 DSH 宿主 + 确定性 LLM mock |
| 4. 内部任务 | Core 由真实原话生成任务输入。独立 Session 的工具调用尝试被 guard 拒绝，仍产出一个事实笔记，Core 只写入派生表。前台没有多出来的回合，内部提示、结果和工具尝试均未写入对话表。 | 真实 DSH 宿主 + 确定性 LLM mock |
| 5. 架构与独立运行 | `python -B tests/core_test.py -v` **3 项通过**，覆盖原文不变、去重、陌生库拒绝、附件引用、人格与派生记忆重启、活动开关。宿主测试还验证同一隔离目录的第二实例被锁拦下。生产 Adapter 和 Core 没有导入测试夹具。 | 独立 Python 进程 + SQLite，另有真实宿主锁测试 |

宿主验收用本机 DSH **0.2.1-rc.3**、Node **22.14.0**、Python **3.14.5**。测试通过原生 Web 认证和 Session RPC 提交合成输入，确定性 provider 观察 DSH 实际组装的模型请求。三个宿主场景分别得到 **10 条原话、1 条派生笔记**，重启并关闭活动后 **12 条原话、revision 2**，静默活动后 **2 条原话、0 条活动正文**。本轮真实模型调用为零。浏览器输入框与渲染没有实点，本机上一轮的渲染阻塞仍是这一验证项的边界。 [上一轮结果](https://github.com/meijn572/dsh-qqbot/blob/f65e65112fbc273968940eaedc01c58b37153033/agent-handoff/RESULT.md)

## 复现与限制

在开发分支进入 `companion/`，执行 `python -B tests/core_test.py -v` 和 `node tests/verify-native.mjs`。后者使用当前机器默认的 DSH/Python 安装路径，支持 `COMPANION_TEST_DSH`、`COMPANION_TEST_PYTHON` 覆盖，需要本机回环连接。实际使用可运行 `node scripts/host.mjs --install 'D:/ds_harness' --python 'D:/python/python.exe' --data-dir .state`，由 DSH 打开隔离 Web profile。活动开关及独立 Core 启动方式见说明。 [运行说明](https://github.com/meijn572/dsh-qqbot/blob/a57bcceadc30610fb019779714f611bb825757b8/companion/README.md)

- **附件**完成了独立 Core 引用保存测试。原生图片上传被当前环境拦在 DSH 附件持久化，宿主返回 `ATTACHMENT_WRITE_FAILED`，同一试验目录中的标准 hard-link 检查也返回 `EPERM`。测试在保留宿主限制的情况下记录该阻塞，文本闭环正常完成。Core 仅持久化已被 DSH 接收的引用和名称。
- **保真边界**以持久原生历史与符合规则的完成正文为证据。用户已读、取消残片的实际渲染与真实模型的自然静默仍需单独验证。首版对话采集是实时链路，宿主断电造成的缺口、历史回放回补和自动恢复属于后续工作。
- **实现取舍**是绑定一个 profile 的配置主体，活动机会按宿主启动一次而不是持久提醒，Core 进程异常后通过宿主重启恢复连接。内部任务先采用独立 Session，避免把任务提示写入主会话。职责边界按任务执行，原生 DSH 为唯一交互入口。可从当前开发分支直接做独立验收。
