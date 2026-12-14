# Companion

GPT 订阅授权与独立试用见 [Companion GPT 本机试用](GPT-TRIAL-2026-12-15.md)。

Companion 在原生 DSH Web 中运行。TypeScript Adapter 接入原生会话、事件与工具，独立 Python Core 用 UTF-8 JSON Lines 管理 SQLite v10。本分支面向 DSH Desktop 0.3.0-rc.2，使用 Node 22 和 Python 3.14 做离线验收。参见[宿主迁移与验收报告](DSH-030-2026-12-15.md)。

## Windows 专属 Web 试用

将 0.3.0-rc.2 独立安装到代码仓库的同级目录 `dsh-0.3.0-rc.2`，或按实际位置设置 `$install`。旧版安装和旧试用目录保持独立。已有本分支检出时可以直接从仓库根目录设置 `$install` 及后续变量。

```powershell
$code = Join-Path $env:LOCALAPPDATA 'CompanionTrialCode030'
git clone --single-branch --branch refactor-010-dsh-030 https://github.com/meijn572/dsh-qqbot.git $code
Set-Location $code
$install = (Resolve-Path '..\dsh-0.3.0-rc.2').Path
$python = 'D:\python\python.exe'
$trialRoot = Join-Path $env:LOCALAPPDATA 'CompanionTrial030'
$state = Join-Path $trialRoot 'trial-01'
$personaFile = Join-Path $trialRoot 'persona.txt'
New-Item -ItemType Directory -Force -Path $trialRoot | Out-Null
'请用中文陪我聊天，语气自然。' | Set-Content -LiteralPath $personaFile -Encoding UTF8
node companion/scripts/host.mjs --trial --install "$install" --python "$python" --data-dir "$state" --persona-file "$personaFile" --review-timeout 300
```

按实际安装位置修改 `$install` 和 `$python`，把示例中文换成自己的人格。可用 `--initial-profile-file <UTF-8 文件>` 提供初始画像，默认空。初始值只在创建库时使用，之后的人格和画像沿用数据库中的历史与修订。

浏览器打开原生 DSH。也可在同一终端复制 `dsh web:` 后的完整地址。地址使用本机 `127.0.0.1` 和每次分配的端口，首次进入用到地址中的本地登录信息。需要只打印地址时加 `--no-open`。会话、配置、工作区和 SQLite 都放在 `$state` 下。

在 Web「设置 → 模型」配置试用所用的 DeepSeek 或支持的自定义模型路由，用聊天输入框的模型菜单选择。根据所选路由在本 profile 登录或保存自己的密钥。启动器隔离继承的模型凭据环境变量，DSH 只可使用该试用的本地凭据和试用目录下自行配置的 `.env`。支持思考强度的模型可在模型菜单调整，支持自定义预算的模型可在模型设置中填写上下文窗口与最大输出 token。

聊几轮后在普通聊天框输入「请整理一下近期经历」。模型可用 `review_choose` 开始或暂缓。实际进入整理时会在同一会话出现独立回合。可用下面的只读命令按 Session、turn 和 attempt 核对是否真的结算。建议先用几轮可核对的经历观察原话、索引复用、证据和小本本，再开始日常试用。整理期间发出的普通消息会排队，包括浏览器的插话发送方式。保持单个试用 Host，先等待本轮结算再请求下一轮。整理超时默认 300 秒，可用 `--review-timeout 30` 到 `--review-timeout 1800` 调整。失败保留原批次供手动重试。标题走本地回退，自动整理和长期回顾关闭。

在启动终端按 Ctrl+C 停止。在新 PowerShell 中重新设置 `$install`、`$python`、`$state`，从同一检出目录执行下面的命令继续。第二组独立实验用一个新的空数据目录，并再次提供 `--persona-file`。

```powershell
node companion/scripts/host.mjs --trial --install "$install" --python "$python" --data-dir "$state" --review-timeout 300
```

### 只读查看试用记忆

```powershell
& $python -B companion/tests/inspect_db.py (Join-Path $state 'companion.sqlite3') --summary
& $python -B companion/tests/inspect_db.py (Join-Path $state 'companion.sqlite3')
```

第一条查看当前角色、开放和关闭入口、整理游标与最近 Review。状态 `active` 表示处理中，`ready` 表示已确认暂存计划，`completed` 与 `receipt` 对应实际提交。失败、超时、取消和暂缓有各自状态。第二条为完整本地视图，可查 `dialogue` 原话、`node` 与 `revision` 索引、`edge` 连边、`evidence` 证据、`pin_binding` 及会话冻结引用。原话出现只证明已捕获，是否纳入已提交的整理以前进后的 cursor 和对应回执为准。

### 试用配置范围

`companion` 原生 Profile 复用 `dsh-base` 和 `dsh-web-app`。默认 Companion Preset 只加原生上下文压缩，模型只看到 Companion 工具。启用同会话 Review 和 global pin。普通启动仍沿用原 Web Profile，Review 默认关闭。只读工具 `global_pin_list` 可分页找出预算外冻结索引，再按返回的 node ID 和 revision 读取。父历史含已注入的 pin 时，fork 继承同一条上下文和对应冻结引用。早于注入点的分支按自身快照注入。压缩移除索引后，下一次主人输入会重新带入该会话的冻结索引，并按当前可见内容重新判断召回。

同会话 Review 逐项试执行暂存计划并回滚，读工具仍只见已提交状态。只有本次主循环请求中的完整材料可确认交付。下一次普通主人输入会带入最近一次整理的最终结算状态，重启后从 Core 恢复。即使宿主回合正常结束，版本冲突也可能使计划失败。请按 `review_attempt.state` 和回执核对，整理过程中的措辞和 `ready` 都不能证明提交。

专属试用会话在普通回合只展示前台工具及 `review_choose`，整理回合切换为整理工具。模型路由仍由 DSH 管理。当前内置 Flash 标识为 `deepseek-flash`。本轮用本地夹具验证原生宿主、工具切换、消息与结算，未调用真实模型。原生 IM 和聊天预设均未接入。

## 在隔离环境验证

从 `companion` 目录运行：

```powershell
python -B tests/core_test.py -v
$env:COMPANION_TEST_DSH = (Resolve-Path '..\..\dsh-0.3.0-rc.2').Path
$env:COMPANION_TEST_PYTHON = 'D:/python/python.exe'
node tests/verify-native.mjs
```

原生脚本使用隔离的 Web Host 和安装包内的 Desktop Host。确定性模型通过真实 session RPC 走完原话搜索、片段读取、索引建立、带证据的画像修订和新会话初始化。脚本还验证原生来源坐标、取消、重启后回放补收、未知身份、合成 followup、附件引用及独立任务结果。Desktop Host 验证不包含 Electron 窗口或真实模型。

在临时 Windows 用户或 VM 中可准备项目的 Desktop profile：

```powershell
node scripts/prepare-desktop.mjs --data-dir .state --python 'D:/python/python.exe' --fixture
$env:DSH_HOME = (Resolve-Path '.state/dsh').Path
$env:DSH_AGENTS_HOME = (Resolve-Path '.state/agents').Path
Start-Process -FilePath (Join-Path $env:COMPANION_TEST_DSH 'DeepSeek Harness.exe')
```

夹具依次输入 `TEST_FIRST I collect amber kites.`、`TEST_BUILD Organize what I collect.`、`TEST_OLD Continue this session.`，再创建新会话，输入 `TEST_NEXT amber kites`。用 `TEST_CANCEL` 检查停止。退出后用 `python -B tests/inspect_db.py .state/companion.sqlite3` 只读检查 SQLite。Electron 用户数据和单实例锁独立于 DSH Home，因此桌面验证需要独立 Windows 用户或 VM。

从仓库根目录设置 `COMPANION_TEST_TRIAL=1` 后执行 `node companion/tests/verify-native.mjs`，验证与实际试用同一套 Profile 和 Preset。设置 `COMPANION_TEST_TRIAL=fixture` 可跳过无夹具启动，运行完整的确定性试用回归。单独设置 `COMPANION_TEST_REPAIRS=1` 后执行同一命令，可用临时数据库和确定性夹具复现队列、并发、丢回包和压缩等场景。

Core 可在 `companion` 目录用 `python -B core/main.py --database <新路径> --subject companion --initial-persona <用户设定>` 运行。当前创建 SQLite v10，支持 Companion v3–v9 的事务升级。v1、v2 或陌生数据库继续拒绝。升级前先停 Host 并独立备份，Adapter 与 Core 一起更新。旧库中已记录的草稿和既有证据保留，升级无法追溯哪些排队输入后来被撤回。跨升级的在途计划保留原有修订默认值。

## Phase 2 图维护

- `memory_search` 支持全图、从 root 向上或向下遍历，以及 `direct=true` 读取一跳邻接。全图按节点 ID，范围按广度优先和相邻 ID 排序。每页最多 30 条、每次最多 128 次索引位置探查，预览最多 500 字符。空页且有 `next_cursor` 时继续，`exhausted=true` 才表示结束。图 revision 改变后重开查询。当前回合可重试续页凭据。
- `memory_read` 返回指定 revision 的正文与冻结证据，以及当前 head、软删除状态、父子、替代节点和绑定。在邻接多于 30 条时可用直接邻接续页。普通搜索和自动召回跳过墓碑，按 ID 仍可读取，保留的边也仍可导航。
- `memory_link`、`memory_reconnect` 要求图 revision 及全部受影响节点的当前 head。增删边依据最终图检查环。合并重接 source 的入边和出边至 survivor，消除重接产生的重复边和自环。拆分显式用 part key 分配全部原边和绑定，保留 source 时可选 `source` 和 `hub_children`。软删除保留边，要撤边时显式重连。旧 ID、证据、相关 revision 始终可查。
- `memory_reconnect` 的 `remove` 与 `add` 列表各最多 128 条，去重后的边并集最多 256 条。`expected_nodes` 必须覆盖并集中的所有端点及其 head revision，最多接受 544 条，即互不共享的 512 个端点加上 32 条余量。
- `pin_set` 用 `expected_version=0` 新建，凭当前版本启停既有绑定。每个节点和 scope 至多一条有效绑定。结构变更必须指明每条有效绑定的去向，空列表表示停用。同 scope 碰撞时检查目标版本，保留现有有效绑定并记入审计。人格/画像仍由独立的角色用途绑定保护。`contextual` 只记录 scope，由 Agent 选择，数据库没有情境匹配规则。
- Phase 2 的绑定通过工具或隔离库查询。真实模型的复述、新事实和弱信号样例待单独批准额度与环境后试验。

## Phase 3 固定批次与结算

一期一个主人记忆域，共享单一整理游标。v6 从游标 0 开始，既有原话也可进入整理。原话捕获 checkpoint、证据引用和整理游标分别保存。迁移将 SQLite 的 `dialogue.row_id` 加强为稳定、正值、严格递增的追加序，禁止更新、删除和替换既有原话。源时间及原会话顺序保留。前台记忆工具仍即时提交。

批次成员和材料快照有各自的范围。成员是整理游标之后的有界连续前缀，完整交付并结算后，游标推进至该前缀的末尾。SQLite v7 在 `review.prepare` 的同一写事务内，把全局最大摄取 `dialogue.row_id` 保存为批次不可变的 `snapshot_through`。整理尝试的原话搜索及续页、材料读取、证据区间都使用这一上限，重试仍用同一快照。可以扩读准备时已存在的批次外原话并引用它们，覆盖要求与游标按原成员计算。后来摄取的原话进入后续快照，即使其源时间更早。普通会话仍可检索最新捕获。整理走 `review.material` 和 `review.evidence_view`，`review.tool` 不开放前台的 `original_read`。

v6→v7 事务迁移时，为已有批次用迁移时的最大摄取序号统一回填一次。该边界代表迁移时可见材料，早于迁移的批次建立时快照无法追溯。原有成员、尝试、交付、暂存和回执保留。迁移后准备的新批次采用各自建立时的边界。

| 私有 Core 方法 | 契约 |
| --- | --- |
| `review.candidate(owner)`、`review.prepare(owner, limit=32)` | 前者只读，返回 `empty`、`new_material`、`prepared`、`in_flight` 或 `retry`。后者冻结游标后的最多 32 个有序成员，空范围返回 null，重复 prepare 复用待结算批次。可手工查询候选。 |
| `review.start(owner, batch_id, session_id, run_id)` | 为待结算批次绑定私有宿主提供的独立 session、run 和 owner。返回含 attempt ID 的 `context` 及基准图 revision。每批最多一个在途尝试，重放同一 run 返回原状态。后续方法将 `context` 置于宿主信封中。 |
| `review.page(context, offset=0, limit=8)` | 按冻结位置分页，返回原话预览、来源、整批未完成交付的数量 `remaining_unread` 和位置 `unread_positions`。预览不计入交付。 |
| `review.material(context, event_id, offset=0)`、`review.acknowledge(context, delivery_id, sha256)` | 材料读取返回 `delivery_id` 和原样 `payload` 字符串。宿主对收到的完整字符串取 UTF-8 SHA-256 并确认。解析 payload 后按 `next_offset` 读取，将 `fragment` 依序拼接并解析为含完整正文、附件引用及来源的原话对象。偏移以 Unicode 字符计，请沿用响应给出的数值。每片最多 8192 字符，最后一片确认后才完成这一成员的交付。可扩读历史，覆盖仍按冻结成员计。 |
| `review.evidence_view(context, first, last)` | 为快照内已完整确认的同会话连续原话签发视图，最多 41 条。暂存时按现有 evidence 参数冻结有序成员，结算时重新校验。 |
| `review.tool(context, name, arguments, call_id)` | 读取已提交状态。写入使用原有工具名和参数，返回 `staged` 及顺序，最多 24 次写操作，每项请求参数最多 256 KiB。同一 call ID 相同参数可重放。 |
| `review.confirm(context, expected_operations)` | 所有冻结成员完成交付、暂存数一致后进入 `ready`。支持零修改，确认后冻结计划。 |
| `review.finish(context, terminal_id, outcome)`、`review.cancel(context, terminal_id)`、`review.status(context)` | 私有宿主提供最终成功、失败、取消、暂缓、超时或废弃。成功且已确认时在一个事务内应用计划、保存回执并推进游标。提交前取消丢弃计划，提交后取消可读取原成功回执。相同终局可重放，其他终局报冲突。重启后由宿主查询确凿终局，未知终局可用 `abandoned` 废弃并新开尝试。 |

暂存支持新建、修订、连边、重连、合并、拆分、软删除、持续绑定和角色修订/回滚。新建返回预留 ID 和预计 revision 1，可供同一计划后续操作引用，读取仍只见已提交节点。拆分产生的 ID 和新建绑定 ID 随提交回执返回，可在后续尝试中引用。复杂操作沿用既有节点、边、角色和绑定规则。结构操作传尝试基准图 revision，结算在整体图 CAS 后按计划顺序校验节点 head 与绑定版本。任意前台图变化都会使带修改的旧尝试重新读取，零修改结算仅依赖批次和覆盖资格。

材料确认由可信私有调用方提交，Core 能校验返回内容和确认凭据。实际 DSH 入模、裁剪、原生终局与取消/flush、后台工具注册和输出路由由后续宿主接缝验证。当前候选接口供手工调用，现有 DSH 回归覆盖前台、内部工具守卫和既有输出隔离。宿主向 Core 下发请求时应从运行时获得 owner、session、run 和启停事件；这些字段不暴露为普通工具参数。

隔离回滚先停止 Host。回滚本补丁时切换至 Phase 3 的 v6 基线，使用迁移前 v6 库的副本。回滚整个 Phase 3 时切换至 Phase 2 Patch 1 并使用对应的 v5 副本。升级库可单独留存用于核验。Git 不包含本地 `.state/` 数据库。

## Phase 4 探索入口和长期回顾

探索入口是一段可自由编写的自然语言导航。模型可以据此重新考虑一个现象、问题或反例，也可以直接从 DAG 和原话寻找方向。正式认知仍存放于 DAG。入口只记录稳定 ID、内容、开放或关闭状态、创建与更新时间、最近一次成功审视时间和并发版本。入口可以在证据不足或继续追踪价值降低时关闭，原记录保留，并可重新开放。

受信宿主使用 `exploration.start(owner, session_id, run_id)` 建立独立长期 run。Core 按可信身份返回 `context`、原话摄取高水位 `snapshot_through` 和基准图 revision。长期回顾可以查看快照内任何时期，无固定前缀覆盖义务。Phase 3 的固定批次、覆盖校验和整理 cursor 保持独立。原话搜索、分片材料及证据视图共用对应执行的高水位，后来捕获的材料留给新的快照。DAG、角色和入口读工具查看已提交状态，结构变更凭图 revision、节点与绑定版本校验，入口各自使用 version CAS。

| 私有入口 | 行为 |
| --- | --- |
| `review.describe(context)`、`exploration.describe(context)` | 返回适用于对应可信执行的工具描述。前台 `host.describe` 继续提供正常记忆工具。 |
| `entry_list(status, cursor, limit)`、`entry_read(entry_id)` | 通过 `review.tool` 或 `exploration.tool` 调用。列表默认开放入口，支持 closed 和 all，最多 30 条并按稳定创建顺序返回预览。游标排除首查后新建的入口，状态筛选使用各页当时的已提交值。完整读取返回正文、版本和该执行的阅读凭据。 |
| `entry_create(content)`、`entry_update(entry_id, expected_version, content)` | 通过同一可信工具入口暂存。新建返回预留 ID 与预计 version 1，结算前其他执行无法读取它。内容最多 4000 字符。 |
| `entry_close`、`entry_reopen` | 接受 `entry_id`、`expected_version` 和可选 `content`。版本冲突提示当前版本，方便重新读取。 |
| `entry_mark_reviewed(entry_id, expected_version, read_receipt)` | 需本执行完整读取该版本后显式申请。列表、读取及选中本身均只读。成功结算才设置 `last_reviewed_at`，时间以 UTC 毫秒保存。若同一计划还将修改该版本，先暂存审视操作，再凭递增版本修改。 |

两类执行复用原话交付、证据冻结、依序暂存、回滚与终局回执。在长期回顾中用 `exploration.material`、`exploration.acknowledge` 和 `exploration.evidence_view` 获取并确认原话。随后可选零项或多项变更，`exploration.confirm` 锁定暂存计划，受信宿主通过 `exploration.finish` 的最终成功提交。结算在单个 SQLite 事务校验版本并提交入口、DAG、角色或绑定变更及机器回执。前台若已改变图，长期回顾需在新 run 重读。取消、失败和超时丢弃暂存，进程中断后可查询并由宿主显式废弃未知终局。相同终局重放返回持久回执，已结算的调用可以用 `exploration.status` 查询。回顾可纯探索，机器回执没有独立的自然语言总结字段。

SQLite v8 在事务中新增入口、长期 run、交付和暂存表，并为 Phase 3 暂存表加入可空的预留入口 ID。迁移保留既有数据及在途计划。隔离回滚先停止 Host，再切换至 Phase 3 Patch 1，并使用升级前 v7 库的副本。v8 单独保存供核验。Phase 4 由确定性私有宿主夹具验证，真实 DSH 后台 Session、工具注册与入模、终局和取消事件映射、调度及投递由 Phase 5 接入。

## 原话、上下文和执行

- 以主人消息实际追加到本会话回合时的内容和时间为准。仅入队的消息仍可编辑、移除或改道，尚不进入原话与整理快照。已入场后取消的用户输入仍可追溯。
- 普通记忆、人格和画像修订省略 `evidence` 或 `related` 时分别继承当前依据。传列表替换，传 `[]` 清空。角色回滚仍按目标版本恢复并记录关联。
- Core 协议 v4 的 `host.describe.foreground_writes` 列出必须提供 `call_id` 的前台写工具。Adapter 用步骤号和调用 ID 组成标识，Core 按会话、回合和该标识原子保存结果。超时且回合仍有效时，Adapter 用相同请求重试一次。同标识不同参数会报冲突，新调用独立执行。
- `trustedOwnerProfile` 默认为 false。隔离启动器为专属于主人的本机 profile 配置该选项，使用宿主会话与原生 RPC 来源。RPC ID 用于入场和去重，单独使用它无法验证身份。未经信任的 profile、子 agent、侧对话和内部执行均无主人记忆工具权限。侧对话可能继承父会话可见的历史。配置只适用于本机受控单主人 profile。
- Core 用本次会话、回合和实际读工具视图绑定证据。搜索结果仅预览，`original_read` 返回完整消息及有序上下文。证据可选择一个或多个已读片段，版本历史保存成员 ID，迟到消息不改变原引用。长片段可分次读取，现有对话上下文不自动作为证据。
- 原话可独立全域或范围搜索及分页，索引使用同一数据上的有界 DAG 查询。首版以字面关键词查原话和索引。新回合少量自动索引召回允许为空，通过原生上下文一次进入模型历史。画像与人格的固定快照按逻辑会话持久保存；对当前认知的修订通过工具回执读取。角色、索引历史和原话都不产生外部动作权限。
- 只保存真实用户入场记录和成功回合实际由宿主持久化的助手文本，排除推理、工具和纯合成/内部回合。顺序消费原生事件并在 Host flush 后原子保存已确认位置、当前回合所需数据及召回 ID/revision。恢复时直接读取 SQLite 状态，仅在状态欠缺时异步分页回补持久化事件。原 v3 会话首次初始化时也按页补建所需状态。没有宿主持久化副本的记录无法回放。源时间与 SQLite 摄取序各有职责。附件保存引用，不复制内容。原话记录不能证明用户已看到屏幕内容。
- 自动短笔记已退出产品路径。现有静态模块、通用的主会话 followup 和独立执行请求仍可验证。独立请求按本次原生 Session 和输入事件收集结果，成功或失败由 Core 保留终态回执。重启后可查已提交回执。同会话新增整理与 global pin 在 Phase 5.3 专属试用中启用。例行批次仍留待后续。

回退时先停止 Host，再使用目标版本的代码和对应版本的独立数据库备份。专属试用可以使用新的空数据目录。
