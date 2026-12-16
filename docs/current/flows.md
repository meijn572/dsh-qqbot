> 版本：2026-12-06
> 对应代码：service/server.py, service/scheduler.py, service/task_config.py,
> bridge.py @ 25af154
> 状态：当前有效

# 现在的流程总览

## 〇、调度器现在有两个（2026-12-01 起）

**服务（service/scheduler.py）**：独立线程，10 个 tick。
记忆管线、L4 核心复盘、备份、唤醒在这里。

**桥接（bridge.py）**：`asyncio.create_task` 起的循环，偏聊天和采集 ——
轮询唤醒文件、转发 DSH 冒出来的话、心跳、表情、归档，
**加上四个复盘的真正执行（`review_loop`）**。

**分工：** 纯计时器在后端 scheduler；依赖桥接自己东西的（OneBot 连接、
DSH 会话、文件监听）留在桥接。

**2026-12-01 的例外：** 四个复盘的**闹钟**还在 scheduler，
但**执行**搬到了桥接的人 `review_loop` —— 因为它要在主聊天会话里跑，
只有桥接拿得到那个会话。scheduler 那四个 tick 现在靠
`_moved_in_main()` 自己短路（config 里 `schedule.<node>.in_main = true`）。

## 一、记忆管线

```
每个对话轮次
  召回        服务端 /hook/pre-step → 只搜 L3（12 条上限 / 3000 字）
              插件按 id 去重：本会话注入过的不再注入
  状态注入    hooks/state.mjs，身体每轮带、在做什么变了才带（见 1.1）
  落 L0       turn/end → 判断值不值得存
  交接检查    > 窗口 85%（1M 窗口约 891k）就让她写三块便条，换新会话

每 5 分钟（scheduler._tick_batch，2026-11-23 从桥接挪来）
  POST /batch/run
    L0 → L1：按会话段切批（idle 20 分 / 跨度 40 分 / 最多 80 条）
    mark_lifecycle：只管 L1 过期（机械规则）
    l2_expire：L2 已退役，留个空壳

    ⚠ L3 不在这里产。_batch_run 的注释写着「L3 也不在这里做 ——
      它按时间窗走 /l3/digest」。以前这里是 L3 生产线，改了归并方案后
      只剩 L0→L1。

每天 06:00（scheduler._tick_l3_digest → POST /l3/digest）
  mode = shadow：读 05:40 计划任务生成的 JSON
  **没有 legacy 可退了** —— 那个分支 2026-11-23 删掉，
  现在找不到新鲜 JSON 就跳过这一天
  L3 归并：把一天的便签/原话归成事件
  resolve_segments：算这条事件覆盖哪几批，写 segment_ids
  _lifecycle_review：模型判断 open/closed/dormant
  写 L3（正文 + 标题 + 状态）

每 3 天（scheduler._tick_core_review → POST /core/review，2026-11-23 从桥接挪来）
  plan_core：从已结束的 L3 里挑构成性事件，写 L4

### 1.1 为什么身体每轮带、「在做什么」变了才带

这两条都在 `hooks/state.mjs`，注入成同一条 user 消息：

```text
<dsh-remembers source="state">
身体：有点困，性欲有点感觉。
你在：跟着他一起睡过去，尾巴搭在边上。
</dsh-remembers>
```

**区别不是「变化频率」。** 实测相邻两次注入之间：

```text
身体     没变 420 次 / 变了 25 次   → 94% 是重复
你在     没变  14 次 / 变了  7 次   → 67% 是重复
```

按重复率算，身体更该去重。所以「变得频繁就每轮带」这个说法不成立。

**区别也不是「影响不影响语境」。** 同一个 activity 出现时，身体可以是任何档位：

```text
'跟着他一起睡过去，尾巴搭在边上'（32 次）
    10 次  还行，性欲上来了
     8 次  很困，性欲有点感觉
     7 次  精神很好，性欲上来了
```

两边各自独立，都影响她怎么说话。

**真正的区别是：这条信息她能不能自己看见。**

```text
身体   数值由代码按小时漂移（body_state.drift），她感知不到。
       不告诉她，她会照着旧档位说话 —— 明明「困得睁不开眼」，
       还以为自己精神很好。→ 必须每轮告知。

你在   是她自己写进 state.activity 的。写的那一刻她就知道。
       → 变了提一句是提醒，不是告知。
```

一句话：**观测不到的必须每轮告知；自己写过的不必。**

### 1.2 所以「在做什么」需要过期机制

因为它是她自己写的，写得少就会挂着一句过期的话。实测有 7 次是这样：

```text
activity = '跟着他一起睡过去，尾巴搭在边上'   但身体 = 精神很好
```

那 7 次不是"矛盾"，是 activity 停在几小时前的状态没改。

现在两层兜：

```text
一、唤醒轮的 SKIP 出口挂着一句（只在 activity 超过 6 小时没更新时出现）
    见她思考：「面板还停在"在沙发上缩成一团打盹"（早上那句）。可以更新一句。」
二、current_activity() 不再从 activity_log 猜一句顶上（2026-11-25 关掉）
    空就返回空，面板显示「—」。宁可不说，也不说错的。
```

**2026-11-25 之前它还有一个关键词兜底**（activity 空时猜「在摸鱼」「发呆」），
只在「她还没开始自己写」那两天真被用到过 21 次，之后一直没走到。
```

## 二、服务调度器的 10 个 tick

`scheduler.py` 每轮 `_tick()` 顺序跑这 10 个，每个自己判断到没到点：

```
tick                  闹钟频率        实际周期
_tick_batch           5 分钟          5 分钟      ← 真周期
_tick_core_review     1 小时          3 天        L4 核心
_tick_profile         1 小时          72 小时     画像      ← 已短路
_tick_relationship    2 小时          72 小时     关系两节   ← 已短路
_tick_style           6 小时          3 天        风格      ← 已短路
_tick_review          6 小时          3 天        人格复盘   ← 已短路
_tick_l3_digest       每天 06:00 后   每天一次    L3 归并
_tick_l3_review       1 天            7 天        生命周期复查
_tick_backup          每天 03:00      每天一次    备份
_tick_wake            随机间隔        按配置      唤醒
```

**标「已短路」的四个现在什么都不做。** 它们先读 config 的
`schedule.<node>.in_main`，是 true 就直接 return —— 执行交给桥接的
`review_loop`（见 2.2）。留着 tick 是为了「哪天想退回去，翻一个开关就行」。

**两列不是一回事。** 闹钟只负责叫醒，跑不跑由端点自己读 `meta` 判断。

为什么闹钟比周期密：

```
一、后端重启会丢计时器。写「3 天」的话重启后从 0 重新等，实际可能拖到 6 天
二、密一点失败了能早点重试
三、空探很便宜 —— 就读一行 meta，不查库不调模型
```

### 实际运行状态（2026-11-23 21:40 查 meta）

```
项目              最后运行        距今        周期
画像刷新         11-21 20:52     2.0 天      72 小时
风格复盘         11-23 19:33     2.1 小时    3 天
关系刷新         11-22 03:03     42.6 小时   72 小时
人格复盘         11-21 21:35     2.0 天      5 天
L3 归并          11-23 17:22     4.3 小时    24 小时
L4 核心复盘       11-21 17:22     2.2 天      3 天
```

**上面这张表是 11-23 的快照，周期已经变了。** 现在四个复盘都是 3 天左右
（`profile_refresh` 72h / `relationship` 72h / `style_review` 3d /
`persona_review` 3d），而且它们的执行者已经不是 scheduler 了。

### 2.2 四个复盘怎么跑（2026-12-01 起）

```text
bridge.review_loop（每 10 分钟一轮）
  ├─ 按 REVIEW_ORDER 逐个试：(profile, relationship, style, review)
  ├─ 一轮只跑一件，跑成 break —— 四个都到期也不会连着堵十几分钟
  ├─ 面板/窗口都不挡；窗口压力到 80% 时 force 提前跑
  └─ 跑成后：只有 review（人格复盘）换会话，其余三个不换

单跑一个任务（review_once）：
  POST /task/next  → service 拼好题目（不跑不写）
  internal_turn    → 主聊天会话跑一轮，timeout 600s
                     · 题目以「（内部整理」开头，插件整轮跳过、不进 L0
                     · SUPPRESS 期间 session_watch 不转发
  POST /task/apply → 她的原话整段送回去，service 挖 JSON 并落库
```

**为什么只有 review 换会话：** 四个都换 = 一晚上连换四次、交接写四遍。
review 排在最后，它换完那一份 system prompt 里已经带着刚更新的画像和关系两节。

**为什么跑在主会话里：** 那三天的原话本来就在上下文里，不用
`read_window` 再读一遍（一次 2~5 万字、24 次工具调用）。
子进程那条路留着当回退：`tasks/<name>.py` 的 `run()` = `prepare` + 子进程 + `apply`。

### 四个任务模块

```
service/tasks/profile.py        画像刷新 → 重写「我眼中的他」
service/tasks/relationship.py   关系刷新 → 重写「最近关系」「我们之间」
service/tasks/review.py         人格复盘 → 产候选，不直接写人格
service/tasks/style.py          风格复盘 → 产「表现」段的修改提议
```

**它们的入口是 `POST /task/<name>`，不是 `table.py` 里的固定路由。**

```python
# server.py:384
if path.startswith("/task/"):
    name = path[len("/task/"):].strip("/")
    import tasks as task_mod
    self._json(200, task_mod.run(store, llm, embedder, name, body))

# tasks/__init__.py
TASKS = {
    "profile": "tasks.profile",
    "style": "tasks.style",
    "relationship": "tasks.relationship",
    "review": "tasks.review",
}
```

`tasks/__init__.py` 的注释把边界写得很清楚：

```
/input  只给素材，不调模型，无副作用
/task   调模型、写库、维护会话，有副作用
```

### 三个进程 / 线程的边界

```
记忆服务进程（server.py）
  ├─ 端点层：/task/*、/task/next、/task/apply、/batch/run、/l3/digest、
  │          /l3/review、/core/review
  └─ 调度层：scheduler.py（同进程的子线程）
       所有 tick 都走 HTTP 调自己的端点

桥接进程（bridge.py）
  ├─ 调记忆维护端点：只有 review_loop → /task/next、/task/apply
  └─ 其余循环依赖它自己的 OneBot 连接 / DSH 会话 / 文件监听

Windows 计划任务
  └─ QQBot_L3Shadow（05:40，独立的一次性会话）
```

**调度和端点没有交叉（2026-12-01 之后 /task/* 的调用方变了）：**

```
端点                谁在定时叫
/batch/run          scheduler（_tick_batch，5 分钟）
/core/review        scheduler（_tick_core_review，1 小时闹钟 / 3 天执行）
/l3/digest          scheduler（_tick_l3_digest，每天 6 点后）
/l3/review          scheduler（_tick_l3_review，1 天闹钟 / 7 天执行）
/backup             scheduler（_tick_backup，每天 3 点）
/task/*             桥接 review_loop（每 10 分钟一轮）  ← 原来在 scheduler
```

**那四个 scheduler tick 现在还在，但会自己短路**（`_moved_in_main`），
所以同一个任务不会被两边同时叫。

## 三、聊天相关的循环（bridge）

```
inject_watch          轮询主动唤醒文件 → 当一条消息喂进对话流程
                      10 分钟节流（LAST_WAKE_TS）
session_watch         8 秒轮询。DSH 自己冒出来的话（主动开口）转发到 QQ
                      SUPPRESS > 0 时只推进基线，不转发
review_loop           10 分钟一轮，四个复盘（见 2.2）
heartbeat             写 health.json 给面板判断桥是否活着
schedule_flush        延迟消息合并发送
```

**`session_watch` 有两个已知的口子，都修了（2026-12-04）：**

```text
build_handoff 不在 SUPPRESS 里 → 整份交接被切成 11 个气泡发到 QQ
_handle_wake_event 不占 chat_lock → 唤醒轮换会话时可能插进一条消息
```

细节见 `handoff-leak-to-qq.md`。

## 四、采集和维护类循环（bridge）

```
observation_archive   10 分钟轮询，凌晨把可观察数据归档到 data/raw
sticker_review_loop   1 分钟轮询，时间窗口内表情按 rel 去重，每张处理一次
sticker_meta_loop     3 秒轮询，等收藏完成后把图注补进索引
lexicon_review_loop   3 分钟轮询，词库复盘
report_watch          45 秒轮询
qzone_loop            QQ 空间发布
autonomy_loop         自主行为
group_proactive_loop  群聊主动说话（已关：enabled=false，loop 直接返回）
```

## 五、当前关闭的

```
schedule.diary.enabled          = false    日记不写（最后一条 11-15）
schedule.group_slang.enabled    = false    群黑话不抽
PROACTIVE_SAY_ENABLED           = False    私聊主动说
PROACTIVE_LOOP_ENABLED          = False    私聊主动循环
group_proactive.enabled         = false    群主动说话（2026-12-16）
group_activity.enabled          = false    群接话 / 群插话（2026-12-16）
```

**群聊现在只剩「被 @ / 被戳」一条回复通路。** 关掉的是两条：
`group_proactive`（她隔几小时自己在群里说一句）和 `group_activity`
（非被叫到的群消息按概率插话 + 追话窗口）。

`group_activity.enabled=false` 之后，群里任何没叫到她的消息都走
`collect_quietly`（只收图/记摘要，不回）。**已经在合并窗口里的消息**
照旧并进同一批 —— 那是同一条被 @ 的话的后续，不算接话。

**被 @ 了还是回的。** `addressed` 那条通路没动（@bot / 戳一戳 / `forced`）。

## 六、工具（她可主动调用）

**插件一共注册 20 个**（`plugins/dsh-remembers/tools/`）：

```
search_events     按意思搜 L3，只返回 id/标题/正文，不带原话
read_event        按标题或 id 取一条事件的完整正文 + 全部原话
search_segments   按话题搜一段过去的对话
search_quotes     只搜原话（他和她说过的那句）
read_window       按时间窗口取便签 + 原话（2026-12-01 起带 mood）
get_open_thread / list_open_threads   还开着的事
write_note / remember_agreement / set_my_activity / read_diary / read_activities
表情包：find_meme / learn_meme / mark_meme_used / sticker_meta / sticker_lookup
词库：learn_word / lexicon_lookup / lexicon_search
```

**给运维看的：**

```
POST /l3/status     上次 L3 归并什么时候成功的、有没有连败、最近跳过哪些天
POST /l3/digest     手动补跑一次（body 可带 force）
```

## 七、异常怎么被发现

**不用兜底，只要第二天能看见。**

```text
面板概览页顶部   异常栏，只在有问题时出现
  检查            L3 归并几天没成功 / 桥接心跳 / 端口
  空列表 = 正常   整栏不出现

POST /l3/status  L3 归并的详细状态
  last_ok_at           上次成功
  days_since_ok        距今几天
  consecutive_fails    连败次数
  recent[]             最近几天的记录，含 skipped 原因
```

**为什么不做自动重试：** 之前为在正式库试 shadow 把游标退回旧窗口，
JSON 对不上，按设计退回 legacy，而 legacy 拿着错位窗口把 29 条 L1
连同历史事件重归并了一遍，17 条老事件被顺带更新。

重试要处理「窗口怎么对齐」，搞不好就是踩过的那个坑。
L1 便签留 10 天，漏一天随时 force 补。

## 八、删掉的死代码

累计清单在 [archive/removed.md](../archive/removed.md)（按时间倒序，写清
「原本想干什么、为什么废、删了什么」）。

到这里为止删过四类：

```text
2026-11-23   回灌（换会话后重放原话）—— 和交接重复，还制造幽灵对话
2026-11-23   对话预检 —— 46 轮只调 5 次、全是 answer
2026-11-25   任务（create_task/complete_task）—— 链条断的，用户很少用
2026-11-23   ask_him 的消费方 —— 会挤掉「分享/闲聊/关心」三个平级选项
```

**共同点：它们都在替她决定该关注什么。**

```text
任务      你有件事要办        → 挤掉「这会儿该说什么」
ask_him   你有问题想问        → 挤掉「分享 / 闲聊 / 关心」
预检      你该先检索再回答    → 挤掉「直接接话」
回灌      你该记得这几段原话  → 挤掉召回自己挑
```

判断标准不是"有没有用"，是**它会不会把原本开放的判断收窄成一根管道**。

## 九、悬空点

### 9.1 L4 的约定抽取断了

`extract_rules` 删了（零调用），L4 的「约定/底线」不再有自动来源。
`plan_core` 只从「已结束的 L3」里挑构成性事件，不抽规则。

**影响**：核心设定里的那几条底线，以后不会自动变多。

### 9.2 bridge 里一个死函数

```
review_cfg()         bridge.py:1883   零调用
                     它读 schedule.persona_review，但真正在用这条配置的是
                     service/task_config.py，不是这个函数
```

### 9.3 一次失败的老错误

```
meta.batch_last_error      "llm returned no parseable JSON"
meta.batch_last_error_at   11-14 15:38
```

11-14 那次批量抽取失败过，之后没再失败（时间戳没更新）。

### 9.4 05:40 的 shadow 计划任务

独立于 bridge 的 Windows 计划任务（`QQBot_L3Shadow`），
用 `l3-shadow` profile 起一次性会话。

2026-11-23 改过：`personaEnabled: true`（带画像）、`protocolEnabled: false`
（不给 QQ 接口约定 —— 那是对话格式，归并只输出 JSON）。
