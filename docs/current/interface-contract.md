> 版本：2026-12-06
> 对应代码：service/server.py, service/tasks/, service/api/routes/, bridge.py @ 25af154
> 状态：当前有效

# 接口契约

写于 2026-11-15。阶段一的产出，2026-12-06 按「复盘搬进主对话」重写过一次。

这份文档定义**谁调谁、传什么、返回什么**。
看完应该能判断某段代码该放哪，不需要再问。

对应计划见 [refactor-plan-2026-11.md](../archive/refactor-plan-2026-11.md)。

---

## 一、三个进程，只有后端对外

```text
桥接 bridge.py      不对外，只连 OneBot
插件 dsh-remembers  不对外，只连 DSH 和后端
后端 service        对外暴露 HTTP，是唯一有接口的一方
```

**只有后端需要定义接口。** 桥接和插件都是调用方，它们自己不提供接口。

这简化了很多事：接口清单就是后端的路由表。

---

## 二、后端接口分三类

```text
读写原语    /ingest /search /memories /diary …     已有
素材配方    /input/<recipe>                        已有
任务执行    /task/<name>                           阶段二新增
```

### 为什么分这三类

```text
读写原语   不带判断，纯存取
素材配方   取数 + 渲染，不调模型。可以随便调，无副作用
任务执行   会调模型、会写库。要节流、要锁
```

**调用方能选轻的就别选重的。** 比如只想看看模型会收到什么，调 `/input/diary`，
不要调 `/task/diary`（后者会真的写日记）。

---

## 三、接口清单

### 3.1 读写原语（已有，不改）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/ingest` | 写一条记忆 |
| POST | `/search` | 检索 |
| GET | `/memories` | 列表（tier/q/limit/offset） |
| GET | `/diary` | 日记列表 |
| POST | `/diary` | 写日记（`dry_run: true` 只调模型不落库） |
| GET | `/persona` | 人格（含渲染好的 text） |
| POST | `/persona` | 改人格 |
| GET | `/state` | 运行时状态（含渲染好的 render 块） |
| POST | `/state` | 改状态 |
| POST | `/activity` | 活动日志 |
| GET | `/stats` `/health` | 统计 / 健康 |

### 3.2 素材配方（已有，不改）

```text
POST /input/<recipe>
```

| recipe | 产出 | 谁在用 |
| --- | --- | --- |
| `evidence` | L1/L3 + 原话 | 通用 |
| `diary` | 人格 + 昨天便签 + 相关旧事 + 前几天日记 | 写日记 |
| `review` | 人格(展开来源) + 3 天窗口 + 关系两节 + 最近候选 | 人格复盘 |
| `style` | 人格 + 最近 + 证据(带原话) | 风格复盘 |
| `profile` | 人格 + 最近 + 证据 | 画像刷新 |
| `relationship` | 人格 + 证据 + 最近原话（原 `important`） | 关系复盘 |
| `recall` | 带 query 的多层检索 | 对话、主动说 |
| `recent` | 最近 L0 | 会话重建 |
| `batches` | 按空闲切批的 L0 | 会话重建 |

**返回统一结构**：

```json
{
  "ok": true,
  "blocks": {"persona": "...", "evidence": "...", "diary": "..."},
  "text": "拼好的整块",
  "refs": ["L3:1459", "L0:1234"]
}
```

`blocks` 是分块给调用方挑，`text` 是全部拼在一起。
`refs` 是这条输入引用了哪些条目，人格条目挂来源时用。

**参数可覆盖**：

```json
POST /input/review
{
  "since": 1794500000,
  "until": null,
  "limits": {"L1": 300, "L3": 200, "quotes": false, "max_chars": 24000}
}
```

默认值在 `config.json` 的 `budget` 段，`limits` 只覆盖这次调用。

### 3.3 任务执行（2026-12-01 起拆成三步）

```text
POST /task/<name>        run     拼题 + 起子进程 + 落库（老路，留着回退）
POST /task/next          prepare 只拼题，返回 prompt，不跑不写
POST /task/apply         apply   收外面跑回来的 JSON，落库
```

**为什么拆：** 四个复盘搬进主聊天会话之后，「跑」那一步由桥接做，
service 够不着。所以把「出题」和「落库」拆出来各占一个端点，
中间的模型调用交给 bridge 的 `review_loop`（见 `review-move-plan.md`）。

`/task/<name>` 现在是 `prepare + 子进程 + apply` 的组合，逻辑只有一份。

| name | 做什么 | 写哪 | in_main |
| --- | --- | --- | --- |
| `profile` | 画像刷新 | `persona.user_profile` | ✓ |
| `style` | 风格复盘 | 人格「表现」节（先写提议，人确认） | ✓ |
| `relationship` | 关系复盘 | `relationship` 表（recent 重写 / bond 追加） | ✓ |
| `review` | 人格复盘 | 产出提案，等人确认 | ✓ |

**`diary` 不在这个表里。** 它只有素材配方（`/input/diary`）和
写库端点（`POST /diary`，走 `table.py` 的 `_write_diary`），
没有 `/task/diary` 这个任务模块 —— `TASKS` 字典里只有上面四个。
而且 `schedule.diary.enabled = false`，整条链路现在不跑。

**哪个任务搬到主对话里，看 `config.json`：**

```json
"schedule": {
  "profile_refresh": {"hours": 72, "in_main": true},
  "relationship":    {"hours": 72, "in_main": true},
  "style_review":    {"days": 3,   "in_main": true},
  "persona_review":  {"days": 3,   "in_main": true}
}
```

`in_main: false` 的任务，`/task/next` 直接回 `{"skipped": "not-in-main"}`，
scheduler 照旧叫它的子进程。

**请求**：

```json
{ "dry_run": false, "limits": {...} }
```

`/task/next` 另外收 `force` / `since`（手工补跑用）；
`/task/apply` 收 `raw`（她整段原话）或 `data`（已解析的 JSON）。

**返回**：

```json
{
  "ok": true,
  "task": "profile",
  "changed": true,
  "ops": {"ops": {"add": 2, "edit": 1, "merge": 0, "drop": 1}, "missed": []},
  "chars_before": 972,
  "chars_after": 1030,
  "usage": {"prompt": 2157, "cached": 896, "completion": 130},
  "turns": 1,
  "elapsed": 0.83
}
```

三种「没做事」的返回，都不是错误：

```json
{"ok": true, "skipped": "too-soon", "next_in_min": 1439}     // 还没到点
{"ok": true, "skipped": "no-material", "since": 1794500000}  // 这段真没素材
{"ok": true, "changed": false, "reason": "nothing-to-change"} // 模型看完说不用改
```

**和 `/input/<name>` 的区别**：

```text
/input    只给素材，不调模型，无副作用，可以随便调
/task     调模型、写库、维护会话，有副作用，要节流
```

**模型输出的是一条条操作，不是成品**：

```text
模型只管挑   add    新看出来的稳定特征，带 group
             edit   某条写漏了，照抄原句给新句子
             merge  两条是同一件事，照抄两条给一条
             drop   已经不成立，照抄原句

代码负责合并 按原句精确匹配到某一行，就地改/删；匹配不上就跳过并记进 missed
             没被点到的条目一个字都不动；标题认不出的组原样保留

edit 只改说法      「他最近在改作息」不能 edit 掉「他常熬到两三点」——
不换内容           那是在拿短期事替换长期事实，该等它稳定下来再说

为什么不让模型   素材 13k 压着画像 972 字，它会写成 780 字流水账，
重写整份        专业、KPL、作息全没了。给出成品就要它重新表达一遍，
                给行级操作它才只做判断。
```

**素材按时间窗取，不按条数**：

```text
窗口起点   meta 表里的 profile.last_run，上次模型跑通时写
窗口大小   由 schedule.profile_refresh.hours 决定，默认 24 小时
节流       不到点直接 skipped，不调模型

为什么     「最近 90 条」跨 5-8 天，每 2 天跑一次等于同一批读 2-3 遍。
           实测：90 条 11334 字 / 1 天 1410 字。频次改了也没用，
           因为它本来就没在看时间。
```

**会话管理**：

```text
不累积历史                模型看到自己上次输出过，会判断「没变化」回空对象
                         跟缓存无关 —— 缓存按字节算，不分会话

缓存命中多少看素材重复度   素材每天变（按时间窗取）→ prompt 2391 / cached 1024 = 43%
                         连着跑同一份素材          → prompt 10287 / cached 9472 = 92%
                         想提高命中率就把不变的说明写进 system，别攒历史
                         带历史是纯支出：多出来的是把上次读过的东西再发一遍

跨次状态靠业务数据         画像本身 / 人格各节 / proposals 文件 / meta 的 last_run
                         上一次的结论已经写进数据了，不需要再看原始 JSON

同一次运行内要分步         自己拼 messages 数组调 llm.chat_messages
                         中间产物没落库，不需要落表也不需要轮换

task_session 表            只当「上一次模型原样输出」的调试窗 ——
                         每轮覆盖写一条，下一轮不读。turns 是累计调用次数

                         现在每个任务一行：
                         l1 / l1_compress / l2 / l3 / profile …
                         出问题直接 SQL 看它上次的输入和原样输出，
                         比翻日志快，也比「只有落库结果」多一半证据

同一个 task 加锁           不能并发
```

**为什么不该累积历史**：

```text
第 1 轮    正常输出
第 2 轮    模型看到上次输出过，判断「没变化」 → 空对象
第 3 轮    继续空
```

复盘每次都是独立判断，模型却误以为在做连续对话。

---

**任务的提示词怎么拼**：

```text
system   任务说明（永不变）+ 人格（偶尔变）
user     本轮素材（每天变）
```

顺序有讲究 —— 缓存按前缀字节算，所以 system 内部也要按「多久变一次」排：

```text
[任务说明][人格]    人格变了 → 只有人格那段失效
[人格][任务说明]    人格变了 → 从第一个字节起全失效
```

人格一天最多变一次（复盘应用提案时），这样排一天只有一次缓存打穿。

**每个任务要不要人格**：

```text
profile     不要宪法。画像是它的编辑对象，放 user
style       要，重点在宪法里的「表现」段
important   要
review      要
L1/L3 提取   不要。它读的是「这段对话发生了什么」，不关心她是谁
```

**人格只放一处**：

```text
现在的坑     DSH 维护会话的 system 里有一份（hooks/persona.mjs 注册的 persona 段，
            对所有会话生效），复盘自己的 user 消息里又拼了一份 ——
            同一段 2170 字出现两次：多付一遍 token，而且 user 那份位置靠后、
            权重更高，会把注意力从「这次该做什么」拉回「我是谁」

迁完之后     复盘走服务端直调，不再经过 DSH 的 persona 段，重复自动消失
             那个段继续只服务主聊天，一行不用改
```

**为什么直调不带工具**：

```text
服务端没有地方传 tools=      llm.chat_messages 留了参数，全仓库没人用
                            请求里连工具定义都不存在

DSH 那边相反                 全部已启用工具的定义都编进请求
                            实测空转一轮（只问「只回一个字：好」）要 9500 token

分界线                       要跟外部世界打交道 → DSH（发消息、发表情、刷B站）
                            只读文本、产结构化结果 → 服务端直调
```

---

## 四、插件只调三类

```text
GET  /persona          →  hooks/persona.mjs  包成 <dsh-remembers source="persona">
GET  /state            →  hooks/state.mjs    包成 <dsh-remembers source="state">
POST /input/recall     →  hooks/recall.mjs   直接返回文本
POST /input/evidence   →  hooks/turn_end.mjs 落库前的素材
```

**插件不调 `/task/*`。** 任务是桥接或服务端调度层的事，插件只负责注入。

### 插件的工具注册

```text
tools/*.mjs 每个工具 10-30 行：解析参数 → 调后端 → 返回
不在本地做匹配、判断、状态管理
```

---

## 五、桥接调什么

```text
DSH 的 RPC            发消息、建会话、收回复
后端 /input/*         取素材（黑话匹配、ask_him、召回）
后端 /task/*          触发复盘（阶段三之后）
```

**桥接不直接读写 SQLite。**

---

## 六、数据流

### 一条用户消息

```text
OneBot
  ↓
桥接  去重、合并、决定要不要回
  ↓
DSH  插件注入人格+状态 → 召回 → 模型 → 工具调用
  ↓
桥接  气泡切分、发出去
  ↓
后端  /ingest 写 L0
```

### 一次日记（07:00）

```text
服务端 scheduler 触发
  ↓
后端 /task/diary
  ↓
inputs.run("diary")  取素材
  ↓
extractor.write_diary  调模型（带历史会话）
  ↓
diary_add  落库
```

**这条链现在不跑：** `schedule.diary.enabled = false`，`TASKS` 里也没有
`diary` 这个模块。上面是它还在跑时的样子，留着查旧数据用。

### 一次人格复盘（3 天，2026-12-01 起在主对话里跑）

```text
bridge.review_loop（每 10 分钟问一次）
  ↓
POST /task/next {"name": "review"}          ← service 只拼题，不跑不写
  ↓  返回 prompt（以「（内部整理」开头 → 插件整轮不进 L0）
internal_turn（主聊天会话，timeout 600s）
  ↓  她接着 session 里已有的原话判断，不再 read_window
POST /task/apply {"raw": 她的原话}          ← service 挖 JSON、落库
  ↓
产出提案 → 面板确认
  ↓
rotate_after_review：交接 → 换新会话（只有 review 这么做）
```

**和 11-23 那份的区别：** 那时是「scheduler 触发 → 后端起子进程」，
一次 24 次工具调用、2~5 万字。现在原话本来在上下文里，零工具调用。

---

## 七、判断"这段代码该放哪"的规则

### 三个问题

**一、它需要跨次记忆吗？**

```text
需要  →  DSH 会话（有历史、有缓存）
不需要 →  后端（无状态，每次都从素材重来）
```

**二、它需要调工具吗？**

```text
需要  →  DSH（只有它能调工具）
不需要 →  后端
```

**三、它独占什么资源？**

```text
SQLite       →  后端
DSH 注入点    →  插件
OneBot 连接   →  桥接
```

### 常见误判

```text
"复盘读的是记忆，所以该在后端"
  错在只看数据归属，没看执行特征。
  复盘输入长、频率低，正需要会话缓存。

"人格注入顺手在桥接拼一下就行"
  错在没看缓存。
  人格进 user 消息 = 每轮都变 = 前缀缓存全废。

"插件里算一下表情匹配更快"
  错在没看职责。
  匹配逻辑挪走后端，插件才能只剩下转发。
```

---

## 八、错误处理约定

```text
所有接口返回 {"ok": bool}
失败时带 {"ok": false, "error": "原因"}

/input/*     失败返回 ok:false + 空 blocks（调用方降级）
/task/*      失败返回 ok:false + error，调用方记录日志不重试
             重试由调度层按 next_run 决定
```

**不抛异常穿透协议层。** 服务端内部错误一律转成 `ok: false`。

---

## 九、还没定的

```text
一、/task/review 的产出格式（提案存哪、面板怎么读）
二、任务会话的裁剪策略细节（现在抄 DSH 的 30k / 12 轮）
```

这两条在阶段三会遇到，到时候补进这份文档。

### 曾经想加、后来否掉的

```text
原本想加 GET /prompt/common，让桥接拉跨进程共用的规则。

否掉的理由：那 96 字的 VOICE_RULE 拆开看，大部分不需要共享。

  「提示词里用『你』称呼你」        事实描述，删
  「对话里『我：』是你，『主人：』是九歌」 格式自解释，删
  「写出来用第一人称『我』」        产出要求，每个提示词开头加一句
  「『你』和『我』是同一个人」      防错，同上

真正起作用的不是「这个符号代表谁」，而是「别把谁的事写成谁的」。
后者依赖具体任务对「我做的」和「他做的」的定义，不同任务不一样，
本来就该跟着任务走，不是通用规则。
```
