# 搬移清单：把复盘搬到主对话

日期：2026-12-01
状态：**四个都搬完了（2026-12-01 19:33），开关全开**

---

## 零、已经落地的部分

```
config.json    四个都打开了 in_main：
                 schedule.profile_refresh / relationship / style_review / persona_review
service        task_config.py（新）  读 schedule.*，in_main / interval_hours
               tasks/__init__.py     run(mode=run|prepare|apply) + EXPECT 表
               tasks/{profile,relationship,style,review}.py
                                     prepare / apply / run(=prepare+子进程+apply)
               prompts/{同四}.py     build_task_prompt(in_main=) 两种措辞
               server.py             POST /task/next（出题） /task/apply（落库）
               scheduler.py          搬过来的任务不再叫子进程（_moved_in_main）
bridge.py      review_loop / review_once / rotate_after_review / _svc_post
```

**跑的顺序和换会话的时机：**

```
REVIEW_ORDER = (profile, relationship, style, review)    一轮只跑一件，跑成就收工
ROTATE_AFTER = "review"                                  只有它跑完才换会话
```

**为什么要分轮**：四个多半同时到期，一次连着跑会占着会话十几分钟；
一轮一件、十分钟一件，中间还能插话。

**为什么只有 review 换会话**：四个都换＝一晚上连换四次、交接便条写四遍。
review 排最后，它换完那一份 system prompt 里已经带着刚更新的画像和关系两节。

**验证过的：**

```
四个 /task/next --force    首字「（」、有「原话就在上面」、无 read_window
                （scripts/check_task_prompts.py）
scratch 会话真跑三个新任务  都吐出了可解析 JSON（scripts/try_review_in_main.py）
真会话里跑一轮 review       turns 2→3、压力 +8K、L0 一条没多
                （scripts/run_review_in_chat.py review 6，rotate=False）
```

**没验的：** `rotate_after_review` 没在真会话里跑过（她刚换过会话，为验一次流程
再换一次不值）。它的失败分支都是坏的轻：交接没写成就不换会话、建会话失败就抛出来
被循环接住，两种情况都会留个日志、会话不动。等自然到期（3 天）时看第一次。

**（已补）2026-12-01 20:07 真跑了一次人格复盘，整条路走通了：**

```
20:07:33  开始 review 复盘：题目 4,687 字（会话 16,028 tok）
20:07:43  跑完 9 秒，ok=True changed=True     ← 新增 4 条候选
20:07:47  交接已生成：513 字
20:07:48  新会话 session-8972eac5… 建好、打上标题
20:07:52  复盘后已换新会话，便条 513 字
```

事后查的三件：

```
新会话 turns=1、pressure 14.9K、state 里的指纹和当前的**一致**（下次消息不会重建）
L0 一条没多（20:00 之后只有 19:53~19:59 那三条真对话）
review-proposals.json 里多了 4 条 pending：判断×2、弱点×2
```

---

## 零点二、换会话的上限跟着提了

**问题：会话攒三天要复盘，而上限还是 150K。**

150K 是第一天的量级 —— 会话会在攒够原话之前被换掉，复盘永远等不到三天，
变成「每次换会话顺手复个盘」。

**三层阈值，越靠后越少发生：**

```
0.80 窗口 → 复盘循环触发，跑完换会话（正常路径，约 839k）
0.85 窗口 → 复盘没跑成时，收到消息先写交接再换（bridge 这条，约 891k）
0.90 窗口 → DSH 自己压缩（最后兜底，cordis.patch.yml；原来 0.15 ≈ 157k）
```

```
config    chat_handoff_tokens / chat_context_tokens 两个绝对值撤掉
          换成 chat_handoff_ratio: 0.85 —— 跟着窗口走，不用再手算
bridge    handoff_threshold(win) 按比例算，拿不到窗口才退回固定值
cordis    compaction thresholdRatio 0.15 → 0.90
```

---

## 零点五、顺手修掉的 bug

`service/tasks/style.py` 里 `_diff_bullets` **只有调用、没有定义**。
只要她真给出一段新风格，那里就 `NameError` —— 提议一条都落不下来，
子进程那条路也一样。面板上还能看到的是插件时期留下的旧文件。

这次是 scratch 会话真跑一遍才撞出来的（`review_run.style` 里那行 NameError）。
现在补上了：按行做序列对齐，返回 `[{from, to}]`，上限 20 条，只给面板看。

---

## 一、现在的链路（四段）

```
① service/scheduler.py 的 _tick_review
     每 6 小时探一次，实际周期看 schedule.persona_review.days
     ↓ POST /task/review（自己调自己）
② service/server.py 的 /task/<name>
     task_mod.run(store, llm, embedder, name, body)
     ↓
③ service/tasks/<name>.py 的 run()
     拼 prompt = SYSTEM + build_task_prompt(events, since, until)
     ↓ run_session("profile", prompt, expect="ops")
④ service/session_run.py
     subprocess.run([DSH_EXE, --profile review, prompt])
     起一个一次性子进程，读 stdout 里的 JSON
```

**要搬的只有第 ④ 段。**

**①②③ 全部保留** —— 它们只管「什么时候跑、拼什么、怎么解析」。

---

## 二、搬到哪

**④ 从「起子进程」改成「在主会话跑一轮」。**

```python
# service/session_run.py
run(task, prompt, expect)           # 子进程（保留，作回退）
run_in_main(task, prompt, expect)   # 主会话（新）
```

### 怎么把 prompt 送进主会话：方向反转，bridge 主动来取

```
bridge 的新定时器 review_loop
  ↓ 到点（3 天 / 窗口 80%，取先到）
  ↓ GET /task/next?name=profile       service 返回拼好的 prompt
  ↓ internal_turn(dsh, main_sid, chat_key, prompt)
  ↓ 拿到回复
  ↓ POST /task/apply {name, data}     service 解析 + 写库
```

**为什么不让 service 推给 bridge：**

```
bridge 没有 HTTP 服务端（查过 aiohttp.web 用量 0）
给它加 = 多一套服务、多一个端口、多一份攻击面
而 bridge 本来就有定时器和 internal_turn
```

---

## 三、具体要改什么

### 3.1 service 侧

| 改哪 | 改什么 | 量 |
|---|---|---|
| `tasks/__init__.py` | `run()` 加 `mode` 参数 | 10 行 |
| `tasks/<name>.py` × 4 | `run()` 拆成 `prepare(body)` + `apply(body, data)` | 各 30 行 |
| `server.py` | 加 `GET /task/next`（返回 prompt 不跑）<br>加 `POST /task/apply`（收 JSON 写库） | 40 行 |

**最后一条是最大的改动** —— 现在 `run()` 是一体的（拼+跑+写库），
要拆开才能让 bridge 插手。

### 3.2 bridge 侧

| 改哪 | 改什么 | 量 |
|---|---|---|
| `bridge.py` | 加 `review_loop()` | 60 行 |
| `bridge.py` | `run()` 里 `create_task(review_loop(dsh))` | 1 行 |
| `bridge.py` | 复用 `chat_lock`，复盘时占锁 | 5 行 |

### 3.3 提示词侧

| 改哪 | 改什么 | 量 |
|---|---|---|
| `tasks/<name>.py` × 4 | prompt 开头加「（内部整理，不回复用户）」 | 各 2 行 |
| `prompts/<name>.py` × 4 | 把「用 read_window 读原话」改成「这段对话里说过的都在上面」 | 各 5 行 |

**第二项是关键。** 不这么改，她在主会话里还是会调 24 次工具。

---

## 四、要处理的失败情况

**`/task/next` 返回 prompt，「写库」在 `/task/apply`，中间隔着一次 DSH 调用。**

```
甲  service 不记「跑过」，下次再来       代价：可能重复跑
乙  bridge 重试                          代价：复杂
丙  和现在一样 —— 跑坏了就报错，面板能看到   现在的做法
```

**我倾向丙。** `review_runs` 已经会记录失败。

---

## 五、一个简化机会（现在不做）

**四个复盘的 `run()` 里，「解析 JSON、清洗 ops」可以共用，不用各写一遍。**

**但现在不动** —— 搬到主会话本身已经要改四个文件，再同时重构风险叠加。

**等搬完、跑通了再收。**

---

## 六、实施顺序

```
1  tasks/__init__ 加 mode + server.py 加两个端点      骨架
2  profile 拆 prepare / apply，子进程模式仍能跑       第一个，验证不破坏
3  bridge.py 加 review_loop                          接通
4  真跑一次 profile 复盘，端到端验收                   验收
5  relationship / style / review 依次跟上             复制模式
6  四个 prompt 加「（内部」前缀 + 改证据获取方式        配套
```

**先做一个验证，通了再复制。不要四个一起改。**

---

## 七、要你确认

```
一、bridge 主动来取（GET /task/next），还是 service 推？
二、先拆 profile 一个验证，还是四个一起？
三、拆的时候顺手把「解析 JSON」收成共用吗？
```

**我建议：bridge 主动取 / 先 profile 一个 / 共用等搬完再说。**
