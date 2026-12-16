# 群聊的主动说和接话先彻底关了

日期：2026-12-16

---

## 一、关了哪两条

群里她会说话一共有三条通路，这次关掉前两条，只留第三条：

| 通路 | 什么时候说话 | 开关 | 现状 |
| --- | --- | --- | --- |
| 群主动说 | 隔 180–360 分钟自己在群里开一句 | `group_proactive.enabled` | **关** |
| 群接话 / 插话 | 没叫到她的群消息，按概率插话（0.1），或者她刚说过话 300 秒内的追话 | `group_activity.enabled` | **关** |
| 被 @ / 被戳 | 明确叫到她 | 无（`addressed`） | **留** |

---

## 二、怎么关的

### 2.1 配置（`config.json`）

```json
"group_proactive": { "enabled": false, ... },
"group_activity":  { "enabled": false, ... }
```

`group_proactive.enabled` 原本就有，循环入口自己读。
`group_activity.enabled` 是这次新加的 —— 原来这一组只有概率，没有总闸。

### 2.2 代码（`bridge.py`）

`group_activity_cfg()` 默认里补了 `"enabled": True`（没配这个键的旧配置行为不变）。

`handle()` 里群消息那段：

```python
enabled = bool(cfg.get("enabled", True))
followed = enabled and (time.time() - ACTIVE_GROUP.get(chat_key, 0)) < followup_seconds()
if other_at(event) and not addressed:
    ...只收不回...
if not addressed and not followed and chat_key not in PENDING:
    if not enabled:
        await collect_quietly(await download_images())
        return
    ...按概率插话...
```

**为什么 `followed` 也要乘 `enabled`：** 追话窗口是「她刚在群里说过，接着几句还接」。
只关概率不关追话，她说过一次之后 5 分钟内还是会接。现在那条窗口也关了。

**已经在 `PENDING` 合并窗口里的不拦。** 那是同一条被 @ 的话的后续
（20 秒内的连发），算同一条回复，不算接话。

### 2.3 行为

```
群消息 → 没 @ 她 / 没戳她 → collect_quietly（只收图、记摘要）→ 完
群消息 → @ 她 / 戳她     → 正常走 PENDING → DSH → 回
```

---

## 三、验证

重启后 `bridge.log` 第二行：

```
INFO 群主动：未启用
```

`group_proactive_loop` 进了 `qqbot/domains/group/proactive.py` 的 `loop()`，
第一行 `if not cfg.get("enabled", True): return`，所以不会再起。

`group_activity` 那半边没有启动日志，只能从行为看：群里没 @ 她的消息、
日志里不再出现「群插话机会」。

---

## 四、以后要开回来

改 `config.json` 两个 `enabled` 回 `true`，重启 bridge 即可。
`group_activity` 那组概率/间隔（followup_seconds / gate_skip_probability /
interject_probability / interject_min_gap_seconds / interject_daily_max）
都原样留着，没动。
