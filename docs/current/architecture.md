> 版本：2026-11-23
> 对应代码：service/server.py, service/scheduler.py, bridge.py, panel_readers.py @ c2496eb
> 状态：当前有效

# 架构

这份文档只回答一个问题：**现在这个系统长什么样。**

不写计划、不写历史、不写「以后要做」。那些在 `archive/` 里。

---

## 一、四个进程

```text
:3000   OneBot (snowluma)        QQ 协议端，收发消息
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
L0   原话        1615 条   她和他实际说出口的每一句
L1   索引         587 条   一段连续对话的便签（几十字）
L3   事件         198 条   值得记久的事，带叙事的完整记录（200 字级）
L4   核心          10 条   构成性的记忆，几乎不衰减
```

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
persona          1 行     核心设定（她是 谁）+ 用户画像（他是谁）+ 关系两节
relationship     2 行     最近关系 / 我们之间
profiles         4 行     群友
diary           13 行     日记（功能已关）
meme             5 行     表情包索引
activity_log  2379 行     她做过什么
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
      · 系统提示是固定的几段：接口约定 + 人格 + 预检流程
      · 每轮最后两行是 [[mood:...]] 和 [[state:...]]，不发出去
      ↓
⑥ 桥接拿到回复，剥掉标记，按行拆成多个气泡发回 QQ
      ↓
⑦ turn/end 钩子
      · 判断这一轮值不值得进 L0 → POST /hook/turn-end
      · 顺手把 mood / state 的增量报给状态服务
```

### 上下文什么时候换

```text
会话涨到 150000 tok
  → 让她写一份交接（三块：没完的事 / 刚说定的话 / 还没回他那句）
  → 换新会话，把交接注入进去
```

**为什么不用 DSH 自带的压缩：** 压缩会把一整坨（实测 81% 是历史召回注入）
压成摘要，压出来的未必是接着聊要用的。交接是让她自己挑要带走什么。

---

## 四、六个职责边界

### 桥接（bridge.py，123KB）

```text
做      QQ 收发、消息合并、气泡拆分、标记剥离、会话管理、唤醒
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
server.py (157KB)       HTTP 端点 + 业务逻辑（该拆还没拆）
memory_core.py (137KB)  存储层，SQLite 读写
extractor.py (55KB)     模型调用（蒸馏、复盘、标注）
inputs.py (39KB)        素材配方（取数 + 渲染，不调模型）
scheduler.py (20KB)     定时线程，8 个 tick
tasks/                  四个任务：画像 / 风格 / 关系 / 人格
```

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

## 五、调度全在后端

```text
服务的 scheduler 线程（全部）
  _tick_batch           5 分钟            L0 → L1
  _tick_core_review     10 分钟闹钟       服务端按 3 天节流
  _tick_l3_digest       每天 06:00 后     L3 归并
  _tick_l3_review       7 天              生命周期复查
  _tick_profile         72 小时           画像刷新
  _tick_style           3 天              风格复盘
  _tick_relationship    72 小时           关系刷新
  _tick_review          5 天              人格复盘
  _tick_backup          每天 03:00        备份记忆库
  _tick_wake            随机间隔          唤醒
```

**全部在后端 scheduler 一个线程里。**

2026-11-23 之前还有两个在桥接：`memory_batch_loop`（5 分钟）
和 `core_review_loop`（10 分钟）。它们只调后端接口，
放在桥接里等于让 QQ 那侧替后端计时 —— 桥接重启一次，
积压就晚 5 分钟才被蒸馏。现在都挪过来了。

**桥接里剩下的循环都各有职责**：`inject_watch` 轮询唤醒文件、
`session_watch` 转发 DSH 冒出来的话、`heartbeat` 写存活时间、
`sticker_*` 处理表情、`observation_archive` 归档可观察数据。
它们都依赖桥接自己的东西（OneBot 连接、DSH 会话、文件监听），
不是纯计时器，所以留在那边。

**每个端点只有一个定时调用方，没有交叉。**

**scheduler 的闹钟频率比实际周期密**（比如画像 72 小时一跑，
但闹钟每 2 小时叫一次）——这样失败能早重试，成功则由任务自己读
`meta.last_run` 判断跳过。

---

## 六、人格怎么进上下文

```text
system prompt 的四段（约 7600 字）：

  ① preset 前缀        28 字     「你在和人聊天」
  ② QQ 接口约定      1588 字     怎么发消息、三种标记、示例
  ③ persona          3950 字     画像 + 设定 + 关系两节
  ④ 对话预检流程      2079 字     预检协议
```

**system prompt 在会话创建时冻结。** 改提示词不会自动生效 ——
得换会话。所以有个 `prompt_version`，改了它就会触发换会话。

**人格内容来自三处：**

```text
核心设定    手编，存在 persona.constitution
用户画像    每 72 小时自动重写（tasks/profile.py）
关系两节    每 72 小时自动重写（tasks/relationship.py）
```

---

## 七、她能用什么工具

```text
search_events     按意思搜事件（L3），只返回 id / 标题 / 正文
read_event        按标题或 id 取一条事件的完整正文 + 全部原话
search_segments   按话题搜一段过去的对话（归并流程在用）
read_window       按时间窗口取便签 + 原话（归并流程在用）
```

**前两个是给她自己用的**（不确定记没记过 → 搜；知道是哪件 → 精确取）。
**后两个是归并流程用的**，她平时不该调。

---

## 八、现在的已知问题

**记录在这里，不是待办清单，是「知道但还没动」：**

```text
一、server.py 3482 行，103 个方法塞在一个 Handler 类里
    其中的 B 站（585 行）、QQ（745 行）、L3 归并调度（约 300 行）
    应该拆出去，占了 59%

二、L4 的「约定 / 底线」没有自动来源
    extract_rules 删了（零调用），现在 plan_core 只挑核心事件，不抽规则

三、search_events 是模糊搜，会带进不相关结果
    BM25 命中就放行，不看融合分（有意设计，避免漏掉旧事）

四、L3 有 15 条完全没有来源链接（早期数据，永久无法补）

五、L3 归并现在是单点：05:40 的计划任务失败了，这一天就不归并
    （跳过而非兜底，因为两套写法混着写会让库里的文风掺起来）
    加了可见性：POST /l3/status 和面板异常栏，但没有自动重试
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

---

## 相关文档

- [流程总览](flows.md) —— 所有流程的清单和执行状态
- [接口契约](interface-contract.md) —— 谁调谁、传什么
- [system prompt 结构](sysprompt-structure.md) —— 那四段各是什么
- [L1/L3 写法](memory-writing.md) —— 记忆正文该写成什么样
