# 现在的流程总览

2026-11-23

## 一、记忆管线（核心）

```
每个对话轮次
  ├─ 召回        服务端 /hook/pre-step → 只搜 L3（12 条上限 / 3000 字）
  │              插件按 id 去重：本会话注入过的不再注入
  ├─ 状态注入    hooks/state.mjs，每轮都带当前身体状态
  ├─ 落 L0       turn/end → 判断值不值得存 → memory 表
  └─ 交接检查    > 150000 tok 就让她写三块便条，换新会话

每 5 分钟（memory_batch_loop）
  └─ POST /batch/run
     ├─ L0 → L1：按会话段切批（idle 20 分 / 跨度 40 分 / 最多 80 条）
     ├─ L3 续写或新建（THREAD_SYSTEM）
     ├─ mark_lifecycle：只管 L1 过期（机械规则）
     └─ l2_expire：L2 已退役，留个空壳

每 24 小时（06:00，l3_digest）
  ├─ mode = shadow：读 05:40 计划任务生成的 JSON，找不到就退 legacy
  ├─ L3 归并：把一天的便签/原话归成事件
  ├─ resolve_segments：算出这条事件覆盖哪几批，写 segment_ids
  ├─ _lifecycle_review：模型判断 open/closed/dormant
  └─ 写 L3（正文 + 标题 + 状态）

每 3 天（core_review_loop → POST /core/review）
  └─ plan_core：从已结束的 L3 里挑构成性事件，写 L4
```

## 二、聊天相关的循环

```
inject_watch          轮询主动唤醒文件 → 当一条消息喂进对话流程
                      有 10 分钟节流（LAST_WAKE_TS）

session_watch         8 秒轮询。盯所有绑定会话，DSH 自己冒出来的话
                      （主动开口）转发到 QQ

heartbeat             写 health.json 给面板判断桥是否活着

schedule_flush        延迟消息合并发送
```

## 三、维护类循环

```
core_review_loop      10 分钟轮询，服务端按 schedule.core_review.days=3 节流

observation_archive   10 分钟轮询，每天凌晨把可观察数据归档到 data/raw

sticker_review_loop   1 分钟轮询，时间窗口内表情按 rel 去重，每张只处理一次
sticker_meta_loop     3 秒轮询，等收藏完成后把图注补进索引

lexicon_review_loop   3 分钟轮询，词库复盘

report_watch          45 秒轮询

group_slang_loop      1 分钟轮询（group_slang.enabled = false，不跑）

growth_diary.loop     每天 7 点后写昨天的日记（diary.enabled = false，不跑）

qzone_loop            QQ 空间发布

autonomy_loop         自主行为

group_proactive_loop  群聊主动说话
```

## 四、当前关闭的

```
schedule.diary.enabled          = false    日记不写（最后一条 11-15）
schedule.group_slang.enabled    = false    群黑话不抽
PROACTIVE_SAY_ENABLED           = False    私聊主动说
PROACTIVE_LOOP_ENABLED          = False    私聊主动循环
```

## 五、工具（她可主动调用）

```
search_events   按意思搜 L3，只返回 id/标题/正文，不带原话
read_event      按标题或 id 取一条事件的完整正文 + 全部原话
search_segments 按话题搜一段过去的对话（归并流程在用）
read_window     按时间窗口取便签 + 原话（归并流程在用）
```

## 六、这次删掉的死代码

```
sleep_consolidate   extractor.py  零调用
extract_rules       extractor.py  零调用（L4 的「约定」抽取链路断了）
summarize_episode   extractor.py  _episode 端点第 2581 行就 return
mark_lifecycle 的 L3 机械规则      和模型的每日判断打架
```

## 七、悬空点和死配置

### 7.1 L4 的约定抽取断了

`extract_rules` 删了（零调用），L4 的「约定/底线」不再有自动来源。
`plan_core` 只从「已结束的 L3」里挑构成性事件，不抽规则。

**影响**：核心设定里的那几条底线，以后不会自动变多。

### 7.2 schedule 里五个配置项没有对应循环

查过 bridge.py 和 server.py：

```
l3_review        0 处引用    ← 配置在，代码里没人读
profile_refresh  0 处引用    ← 同上
style_review     1 处，只是注释
relationship     只在读数据时出现，不是循环配置
persona_review   有个 review_cfg() 读它，但 review_cfg() 没人调用
```

**这些配置是历史遗留。实际在跑的是 `core_review`（3 天）
和 `sticker_review`（12 小时）。**

### 7.3 review_cfg() 是死代码

bridge.py:1880 定义了 `review_cfg()`，全文件零调用。
它读的是 `schedule.persona_review`，也就是说「人格定期复查」这条链路从来没接上。

### 7.4 05:40 的 shadow 计划任务

独立于 bridge 的 Windows 计划任务（`QQBot_L3Shadow`），
用 `l3-shadow` profile 起一次性会话。

刚改过：`personaEnabled: true`（带画像）、`protocolEnabled: false`
（不给 QQ 接口约定 —— 那是对话格式，归并只输出 JSON）。

