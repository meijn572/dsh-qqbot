# L3 归并连续失败两次：余额不够

日期：2026-12-02

---

## 一、面板报的是什么

```
异常  L3 归并  连续失败 2 次；上次成功 2026-12-01 06:00
注意  L3 归并 2026-12-02 跳过：shadow-failed-persistent
```

**两次失败是同一个原因，不是两个问题。**

```
05:40  计划任务 QQBot_L3Shadow 跑影子归并 → 崩了，产出 FAILED-*.json
12:00  scheduler 第二次 poke → 找不到 events-*.json → no-fresh-json
```

`_l3_digest_shadow` 只认 `events-*-daily.json`。影子崩了只会写
`FAILED-*.json`，所以服务端连「影子跑过」都看不到，只能报「没有新鲜的 JSON」。

---

## 二、根因：DeepSeek 余额不足

`raw-20261202-054003-daily.log` 里最后一句：

```
dsh: QUOTA: Insufficient Balance (request_id: 665ca78f-...)
```

它在读第三批材料的时候被掐断的（前两批 `read_window` 都成功了）。
所以 `run_status: failed`、`termination_reason: no_json_exit_1`、`events: []`。

**不是代码问题，也不是窗口问题。** 12-01 那次同样是这个任务、这套代码，成功。

---

## 三、已经补回来了

**① 重跑影子**（`run_daily.py`，窗口仍定格在 12-02 06:00）：

```
[daily] 起跑时已过 6:00，仍按 6:00 定格
[daily] 比计划晚了 556 分钟
[shadow] 跑完 77s，exit=0 → events-20261202-151607-daily.json
[shadow] complete，事件 2 条
  [D|update#4000] 认下又犯一遍        135 字
  [D|create]      表上第十一个月      162 字
[audit] 没写 5 条：covered_by 1 ／ not_eligible 4
[audit] 校验通过
```

**为什么可以安全重跑**：`run_daily.py` 的 `--until` 由 `today_anchor()` 算成
当天 06:00，`CMEM_AS_OF` 也定格在那儿 —— 晚几小时跑，看到的材料还是
「06:00 那一刻的库」，和生产那一轮看到的是同一题。

**② 喂给服务端写库**（`POST /l3/digest`）：

```
l1_rows 9 → new 1 / updated 1
shadow_applied: create 1 / update 1 / skipped 0
lifecycle: updated 8 / skipped 12
```

**③ 把游标对齐回日界。** 补跑时服务端把 `l3_digest_at` 推到了执行时刻（15:17）。
留着它会漏东西：L1 的 ts 是**对话发生的时间**，今天 15:13 那几句聊天的 L1
会带 ts=12-02 15:13，明天的窗口从 15:17 起算就跳过去了。

```
l3_digest_at: 15:17 → 12-02 06:00
```

对齐后明天的窗口是「12-02 06:00 → 12-03 06:00」，今天剩下的全在里面；
昨天那 9 条在 12-01 06:00 ~ 12-02 06:00 之间，不在新窗口，不会重复处理。

**④ 顺手修了标题。** 补跑写出来的 `#4044` 标题是「表上第十一个月」——
7 个字，正是刚废掉的那种写法。原因是**影子走的是自己那份 prompt**
（`experiments/l3_shadow/prompt.md`），12-01 批量重写标题时只改了
`service/extractor.py` 的 `THREAD_SYSTEM`，漏了这一份。

```
prompt.md    "title": "五六个字"
          →  "title": "十五到二十五个字，写这件事里发生了什么"
          并补了「坏／好」两组例子和一句说明（认路用的，不是话题标签）
#4044        表上第十一个月 → 刷到AI四周年回顾，看到我在时间表第十一个月才出现
```

---

## 四、现在什么状态

```
l3_digest_at          12-02 06:00
l3_shadow_fails       0
最新 L3               #4044（12-01 21:12）刷到AI四周年回顾，…
                      #4000 被更新成「认下又犯一遍」的叙事
待归并 L1             9 条（12-01 一整天的），已经处理过，只是日期仍是 12-01
余额                  9.99 CNY
```

---

## 五、要不要加兜底

**计划任务目前是「跑一次，失败就算了」**：

```
RestartCount              0
StartWhenAvailable        False
DisallowStartIfOnBatteries True
```

所以 05:40 崩了，这一天就没了，直到面板上出现红条（这次是 9 小时后才被看到）。

**三个选项：**

```
甲  什么都不加
    理由：面板已经能发现；你自己的规矩也是「不用写太多兜底，只要第二天能发现就行」
    代价：发现得晚，得手工补

乙  计划任务加一次重试（RestartCount 2 / RestartInterval PT30M）
    好处：网络抖动、进程崩掉这类**瞬时**失败能自己恢复；重跑窗口不变，安全
    代价：余额不足这种**持续性**失败重试多少次都没用

丙  在乙的基础上，加余额预检
    影子起跑前问一次 /user/balance，低于阈值就写一条 trace 并跳过
    好处：不会白跑一趟、烧掉半截 token
    代价：多一个外部依赖
```

**我倾向乙，不做丙。** 这次真正的原因是余额见底，加多少重试都救不回来；
乙能覆盖的只是另一类（偶发崩溃），便宜、无副作用。丙要多连一个外部接口，
而它挡住的那点浪费（半次跑的量）比维护成本低。
