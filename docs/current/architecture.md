> 版本：2026-12-06
> 对应代码：service/server.py, service/scheduler.py, service/task_config.py,
> bridge.py, panel_readers.py @ 25af154
> 状态：当前有效

# 架构

这份文档只回答一个问题：**现在这个系统长什么样。**

不写计划、不写历史、不写「以后要做」。那些在 `archive/` 里。

---

## 一、四个进程

```text
:3000   OneBot (snowluma)        QQ 协议端（HTTP）；WS 在 :3001
:60773  DSH (qqbot2 profile)     跑模型的那一侧，一次会话一个 agent
:8081   记忆服务                  用 Python 手写，SQLite 存全部记忆
:6080   面板                      只看不改的 Web 界面
```

**另一个独立的东西：**

```text
Windows 计划任务 QQBot_L3Shadow
  每天 05:40 起一个 l3-shadow profile 的一次性 DSH 会话
  读昨天的对话 → 归并成事件 → 写 JSON 到 ~/.dsh-qqbot/runtime/l3-shadow/
  不写库。06:00 生产归并读它，校验后落库。
```

**注意它是单点：** 失败了这一天就不归并（跳过而非兜底）。
没有自动重试，靠面板异常栏发现。2026-12-02 就因为 DeepSeek 余额不足
连挂两天，是手工补的（见 `l3-digest-quota-fail.md`）。

### 为什么是这四个

**记忆服务是唯一有接口的一方。** 桥接和插件都不对外暴露 HTTP。

```text
桥接      bridge.py      独立进程（Python + asyncio）
插件      dsh-remembers  DSH 的插件（JS/ESM）
后端      service/       独立进程（Python，标准库 http.server）
```

**桥接和插件都是调用方**，它们自己不提供接口。这简化了很多事：
接口清单就是后端的路由表。

---

## 二、数据分层

### 记忆的四层

```text
L0   原话      2545 条   她和他实际说出口的每一句
L1   索引       775 条   一段连续对话的便签（几十字）
L3   事件       225 条   值得记久的事，带叙事的完整记录（200 字级）
L4   核心        18 条   构成性的记忆，几乎不衰减
L2   （停产）    286 条   最后一条 11-16，只留存量
```

（2026-12-06 实测。L2 是停产不是清零，见下面那句。）

**L2 已经退役。** 那一层是「模型对一段的猜测/判断」，实测没有额外价值，
反而多一次模型调用。代码里 `l2_expire()` 还在，只做状态流转，不再生成。

### 每一层怎么来

```text
L0   每一轮对话结束时判断「值不值得存」（surprisal 门控）
     · 平淡的、符合预期的（"嗯"、"好的"）不进
     · 注入类的（时间、状态、召回）不进

L1   每 5 分钟跑一次 /batch/run
     · 把新 L0 按时间切批（空闲 20 分 / 跨度 40 分 / 最多 80 条）
     · 一批喂给模型，产一条便签

L3   每天 06:00 跑一次 /l3/digest
     · 读 05:40 计划任务生成的 JSON（那一步才是调模型归并）
     · 校验后落库：新建/续写事件，算覆盖哪几批写进 segment_ids
     · 影子没产出就跳过这一天，不退回旧流程
       （旧流程 2026-11-23 已删）

L4   每 3 天跑一次 /core/review
     · 从「已结束的 L3」里挑构成性事件
```

### 人格和其他表

```text
persona          1 行     核心设定（她是谁，1169 字）+ 用户画像（他是谁，2543 字）
relationship     2 行     最近关系（206 字）/ 我们之间（1421 字）
profiles         4 行     群友
diary           13 行     日记（功能已关）
meme             5 行     表情包索引
activity_log  3466 行     她做过什么
```

---

## 三、一条消息的完整路径

```text
① 他发 QQ 消息
      ↓
② OneBot → 桥接（bridge.py）
      · 合并连发的消息
      · 判断要不要回（有些消息不需要）
      ↓
③ 桥接 → DSH（POST /api/session/prompt）
      ↓
④ DSH 内部，插件 dsh-remembers 的 pre-step 钩子先跑
      · POST /hook/pre-step 到记忆服务 → 召回（只搜 L3，12 条上限）
      · 按 id 去重：本会话注入过的记忆不再注入
      · 状态注入：每轮带当前身体状态
      · 注入成 user 消息，Kind 标成 recall / state
      ↓
⑤ 模型生成回复
      · 系统提示是固定的三段：接口约定 + 人格
      · 每轮最后两行是 [[mood:...]] 和 [[state:...]]，不发出去
      ↓
⑥ 桥接拿到回复，剥掉标记，按行拆成多个气泡发回 QQ
      ↓
⑦ turn/end 钩子
      · 判断这一轮值不值得进 L0 → POST /hook/turn-end
      · 顺手把 mood / state 的增量报给状态服务
```

### 上下文什么时候换

**四种情况会换，换之前都先写交接**（会话坏掉那条写不成是例外）：

```text
一、上下文涨到窗口的 85%（1M 窗口约 891k；以前固定 150000）
    配在 config 的 chat_handoff_ratio，跟着窗口走，不用手算
二、人格指纹变了（改了提示词 / 插件代码 / 画像 / 关系 / profile 开关）
三、会话投影连续读不出（会话坏了）
四、复盘循环：窗口到 80% 先跑复盘，复完换新会话（2026-12-01 起）
```

**会话换得比想象中勤。** 2026-12-04 实测一天换两次：
20:07 复盘后换一次、20:26 人格变了又换一次。
所以「三天一次的 L3 归并」和「会话边界」不是同一个窗口 ——
换会话那一晚，日界窗口会跨两个会话（见 `l3-in-main-effect.md`）。

```text
正常换（一、二）
  → 让旧会话写一份交接（没完的事 / 刚说定的话 / 还没回他那句）
  → 换新会话，把交接注入进去

会话坏了（三）
  → 旧会话都读不出，交接写不成
  → 直接换新会话，空着开始
  → 下一轮召回会把相关的旧事带回来
```

**为什么不用 DSH 自带的压缩：** 压缩会把一整坨（实测 81% 是历史召回注入）
压成摘要，压出来的未必是接着聊要用的。交接是让她自己挑要带走什么。

**回灌已删（2026-11-23）。** 以前换会话后还会把最近几段原话重新注入一遍
（`[[bridge-note]]` 包住，插件整块剥掉、不进 L0）。删掉的两个原因：

```text
一、和交接重复 —— 交接是「她挑出来要带走的」，回灌是「把原话倒一遍」。
   两者同时注入纯属浪费（实测一次 173–570 字，最多 2005 字）。

二、它制造的轮次长得像唤醒轮（user 空、assistant 非空），于是她对着
   回灌内容说的那句也被当成真对话存进 L0 —— 幽灵对话，而且会自我繁殖：
   回灌读 L0 → 她接一句 → 那句又进 L0 → 下次回灌再读出来。
```

---

## 四、四个职责边界

### 桥接（bridge.py，3751 行 / 152KB）

```text
做      QQ 收发、消息合并、气泡拆分、标记剥离、会话管理、唤醒
        四个复盘的**触发**（review_loop，2026-12-01 起）
不做    记忆的判断（哪些该记、怎么记）
不做    人格的渲染（插件和记忆服务负责）
```

### 插件（dsh-remembers，JS）

```text
做      注册 system prompt 段（接口约定、人格）
        注册工具（search_events / read_event / search_segments / read_window）
        实现钩子（pre-step 召回、turn-end 落库）
不做    记忆的存储和检索（都调记忆服务的 HTTP）
```

### 记忆服务（service/）

```text
做      存、取、蒸馏、人格存储、调度
不做    和 QQ 打交道
不做    直接调模型（除了蒸馏和复盘，那是它自己的活）
```

**内部再分：**

```text
server.py (3479 行 / 151KB)   HTTP 端点 + 剩下没拆的业务逻辑
memory_core.py (3288 行)      存储层，SQLite 读写
extractor.py (1316 行)        模型调用（蒸馏、复盘、标注）
inputs.py (928 行)            素材配方（取数 + 渲染，不调模型）
scheduler.py (644 行)         定时线程，10 个 tick
task_config.py (新)           schedule.* 只读一处：in_main / interval_hours
api/routes/ (1128 行)         已拆出的路由：get / hooks / memory / read / table / persona
tasks/                        四个任务：画像 / 风格 / 关系 / 人格
```

**拆分进度：** `api/routes/` 已经拆出 1,128 行（读写原语、钩子、部分 GET），
但 server.py 本体还有 3,479 行 —— B 站、QQ、L3 归并调度都还在里面。

### 面板（6080）

```text
做      展示记忆、人格、状态、日志
        异常提示栏：只在有问题时出现
不做    改数据（除了显式的编辑操作）
        —— 但 /api/review/apply、/api/persona/save 这些是例外，
           都是人在主动操作，不是自动流程
```

**异常栏在后端算，前端只负责显示。** 阈值写在
`panel_readers.alerts_payload()`，检查三项：

```text
L3 归并     几天没成功 / 是否正在连败 / 最近哪天跳过了
桥接心跳    没有心跳文件、或心跳停在 120 秒前
端口        哪个没在跑
```

设计取舍：**只在有异常时整栏出现。** 常驻的绿条没人看，
久了连红条也一起忽略。

---

## 五、调度分在两边（2026-12-01 起）

**注意：闹钟频率 ≠ 实际执行周期。** 每个 tick 只是「到点叫一声」，
跑不跑由端点自己读 `meta` 决定。

### 5.1 服务端 scheduler（10 个 tick）

```text
tick                  闹钟频率        实际执行周期
_tick_batch           5 分钟          5 分钟      ← 真周期，蒸馏本该勤
_tick_core_review     1 小时          3 天        L4 核心
_tick_profile         1 小时          72 小时     画像
_tick_relationship    2 小时          72 小时     关系两节
_tick_style           6 小时          3 天        风格
_tick_review          6 小时          3 天        人格复盘
_tick_l3_digest       每天 06:00 后   每天一次    L3 归并
_tick_l3_review       1 天            7 天        生命周期复查
_tick_backup          每天 03:00      每天一次    备份
_tick_wake            随机间隔        按配置      唤醒
```

**但四个复盘的那四个 tick 现在会自己短路。** `config.json` 里
`schedule.<node>.in_main = true` 的话，`_moved_in_main()` 直接返回 True，
tick 什么都不做 —— 因为「跑」已经交给桥接了。所以上表那四行现在
**只有闹钟，没有实际执行**，跑不跑由 5.2 决定。

### 5.2 桥接 review_loop（四个复盘的真正执行者）

```text
review_loop   每 10 分钟问一次 /task/next
  按 REVIEW_ORDER = (profile, relationship, style, review) 逐个试
  一轮只跑一件，跑成就收工
  window 到 80% 时 force 提前跑
  review 跑完才换会话（ROTATE_AFTER），其余三个不换
```

分工是反的：bridge 主动来取，不是 service 推。因为 service 没有 push 通道，
bridge 也没有 HTTP 服务端。

```text
POST /task/next   → service 拼好题目（只管出题，不跑不写）
internal_turn     → 在主聊天会话里跑一轮（不发 QQ、不进 L0）
POST /task/apply  → 她原话整段送回去，由 service 挖 JSON 并落库
```

**出题和落库都在 service**，bridge 只负责中间那一下 —— 所以子进程和主会话
两条路的业务逻辑还是只有一份（`tasks/<name>.py` 的 `prepare` / `apply` / `run`）。

细节见 `review-move-plan.md`。

**为什么闹钟比周期密：**

```text
一、后端重启会丢计时器。写「3 天」的话，重启后从 0 重新等，
   实际可能拖到 6 天。节流数字存在 meta 里，重启不影响。
二、密一点失败了能早点重试。
三、空探很便宜 —— 就读一行 meta，不查库不调模型。
```

**代价是日志多，所以统一在 1 小时左右就够。**
原来 `_tick_core_review` 是 10 分钟探一次，和别的不一致，
2026-11-23 统一成 1 小时。

**全部在后端 scheduler 一个线程里。**

2026-11-23 之前还有两个在桥接：`memory_batch_loop`（5 分钟）
和 `core_review_loop`（10 分钟）。它们只调后端接口，
放在桥接里等于让 QQ 那侧替后端计时 —— 桥接重启一次，
积压就晚 5 分钟才被蒸馏。现在都挪过来了。

**桥接里剩下的循环都各有职责**：`inject_watch` 轮询唤醒文件、
`session_watch` 转发 DSH 冒出来的话、`heartbeat` 写存活时间、
`sticker_*` 处理表情、`observation_archive` 归档可观察数据，
加上 2026-12-01 起的 `review_loop`（四个复盘）。
它们都依赖桥接自己的东西（OneBot 连接、DSH 会话、文件监听），
不是纯计时器，所以留在那边。

**每个端点只有一个定时调用方，没有交叉。**（`/task/*` 的调用方
2026-12-01 从 scheduler 换成了桥接的 `review_loop`，但仍然是唯一一个。）

**scheduler 的闹钟频率比实际周期密**（比如画像 72 小时一跑，
但闹钟每 2 小时叫一次）——这样失败能早重试，成功则由任务自己读
`meta.last_run` 判断跳过。

---

## 六、人格怎么进上下文

```text
system prompt 的三段（2026-12-06 实测口径）：

  ① preset 前缀        28 字     「你在和人聊天」
  ② QQ 接口约定      2287 字     怎么发消息、四种标记、什么时候可以不回
  ③ persona          5339 字     画像 2543 + 核心设定 1169 + 关系两节 1627
```

（② 以前记的是 1,642 字。12-01 把 `SILENT_REPLY_RULE` 整段挪进协议
「什么时候可以不回」那一节，涨到 2,287 字 —— 换来的是每轮少注入约 200 字。
③ 的构成也变了：核心设定从 3,000+ 缩到 1,169（五节），画像涨到 2,543
（`personaMaxChars` 设成 8000 之后不再被截）。）

**system prompt 在会话创建时冻结。** 改提示词不会自动生效 ——
得换会话。所以有个 `prompt_version`，改了它就会触发换会话。

**指纹还有另一条路：`prompt_code_sig()`。** 它看插件三个文件
（`app.mjs` / `hooks/persona.mjs` / `hooks/state.mjs`）**加上
`cordis.patch.yml`** 的大小+mtime —— 最后那份是 2026-12-01 补的，
因为改工具开关不会自动换会话，旧会话会一直跑旧的一套工具表。

**第四段「对话预检流程」2026-11-23 关掉了。** 那是个独立插件
（`dsh-conversation`），要求她每轮正式回答前先调一次 `preflight_state`，
按返回的 phase 决定回答 / 检索 / 追问。

关掉的依据（实测最近 12 个会话、46 轮）：

```text
调用次数     5 次，全部 action="answer"
             → 从没进过 research 或 ask，等于没改变任何行为
未调用       41/46 轮（协议要求「每轮调一次」，实际没遵守）
代价         协议段 404 字（每请求都带）+ 那 5 轮各多一次模型往返
```

她的推理里还留着这段纯浪费：

```text
「先看 preflight 流程：系统提示里没有【对话预检流程】段落……其实有吗？
  上面有「【对话预检流程】」段落，是的，存在。那我应该调用
  preflight_state 一次。action=answer。」
```

先找段落、确认存在、然后填 answer —— 一轮白跑。

**`web_search` / `web_fetch` / `lexicon_lookup` 仍然在**，真有需要她直接调，
不需要先走一道协议。

**人格内容来自三处：**

```text
核心设定    手编，存在 persona.constitution
用户画像    每 72 小时自动重写（tasks/profile.py）
关系两节    每 72 小时自动重写（tasks/relationship.py）
```

---

## 七、她能用什么工具

**记忆读工具（`plugins/dsh-remembers/tools/`，共 20 个）：**

```text
search_events     按意思搜事件（L3），只返回 id / 标题 / 正文
read_event        按标题或 id 取一条事件的完整正文 + 全部原话
search_segments   按话题搜一段过去的对话
search_quotes     只搜原话（他和她说过的那句）
read_window       按时间窗口取便签 + 原话
get_open_thread / list_open_threads   还开着的事
```

**其余的是写/周边**：`write_note` / `remember_agreement` / `set_my_activity` /
`read_diary` / `read_activities` / 表情包（`find_meme` `learn_meme`
`mark_meme_used` `sticker_meta` `sticker_lookup`）/ 词库
（`learn_word` `lexicon_lookup` `lexicon_search`）。

**2026-12-01 起 `/window` 会带 `mood_actual` / `mood_shown`。**
不加这一列的话，L3 那句「情绪怎么走」只能从散文里猜 ——
而库里躺着 2,348 条 L0 中 808 条她自己写的 `[[mood:…]]`。

---

## 八、现在的已知问题

**记录在这里，不是待办清单，是「知道但还没动」：**

```text
一、server.py 3479 行、102 个方法塞在一个 Handler 类里
    api/routes/ 已拆出 1128 行，但 B 站、QQ、L3 归并调度还在本体里

二、L4 的「约定 / 底线」没有自动来源
    extract_rules 删了（零调用），现在 plan_core 只挑核心事件，不抽规则

三、search_events 是模糊搜，会带进不相关结果
    BM25 命中就放行，不看融合分（有意设计，避免漏掉旧事）

四、L3 有 15 条完全没有来源链接（早期数据，永久无法补）
    只有 14 条 L3 有出边，其余全靠 derived_from 的入边 —— 查的时候别只看 parent

五、L3 归并是单点：05:40 的计划任务失败了，这一天就不归并
    （跳过而非兜底，因为两套写法混着写会让库里的文风掺起来）
    加了可见性：POST /l3/status 和面板异常栏，但没有自动重试
    2026-12-02 就因为余额不足连挂两天，手工补的

六、_l3_digest 里 mode 只判了 shadow
    默认值是 "legacy"，但那个分支 2026-11-23 删掉了。
    如果哪天 config 里的 mode 被改错，这个方法会走完 if 直接落到函数末尾
    —— 不写库、也不 _json()，HTTP 连接就那么挂着直到超时。
    现在 config 是 mode=shadow，所以没被触发，但这是个地雷
```

**2026-11-23 修掉的：**

```text
· 桥接里两个纯闹钟挪进后端 scheduler
· legacy 归并路径删掉（214 行），shadow 失败不再退回旧流程
· 面板 PORTS 里 AstrBot 时代的两个旧端口（6185/6199）删掉
  —— 它们早就没在跑，异常栏一直报假警报
· 面板 .badge 从上线起就没有配色（CSS 里只有一行 margin）
  —— 补了 ok/bad/warn 三套
```

**2026-12-01 ~ 12-04 修掉的：**

```text
· 注入瘦身三项：SILENT_REPLY_RULE 挪进协议、time-context 关掉、recall 不再附原话
· L3 标题重写（218 条，中位 7 字 → 17 字），提示词同步改
· 四个复盘搬进主对话（in_main），换会话上限 150K → 窗口 85%
· 她自己的时间那一轮不再记成「我：」，改「（没发给他）」
· 交接被当成「她自己冒出来的话」发到 QQ —— build_handoff 补进 SUPPRESS
```

---

## 相关文档

- [流程总览](flows.md) —— 所有流程的清单和执行状态
- [接口契约](interface-contract.md) —— 谁调谁、传什么
- [system prompt 结构](sysprompt-structure.md) —— 那四段各是什么
- [L1/L3 写法](memory-writing.md) —— 记忆正文该写成什么样
