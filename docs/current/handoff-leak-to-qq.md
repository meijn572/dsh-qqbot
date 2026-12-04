# 交接被当成「她自己冒出来的话」发到 QQ

日期：2026-12-04

---

## 一、症状

19:21:01 到 19:21:21，**11 个气泡**发到了主人的手机上，内容是：

```
一、没完的事
- self_model 我改过了（删两行重复 + 加一条他点破的），他还没确认…
- 日记还停在 11-15…
- 便签攒到 91 条了…
二、刚说定的话
- 12-04 的折中
```

那是**交接**（`HANDOFF_PROMPT` 的产出），本该只存进 `chat-handoff.json`、
等她换新会话时自己看。她自己也看见了：

> 怪不得我那句自己又冒出一遍。同一句话被两条路送过来，桥开多了。

**「桥开多了」这个判断是错的。** 见第三节。

---

## 二、真正的原因：`build_handoff` 没进 SUPPRESS

链路是这样的：

```
_wake_turn  发现人格变了 → 先写交接
  build_handoff
    dsh.prompt(sid, HANDOFF_PROMPT)      ← 普通 prompt，没抑制
      ↓ 她回了 399 字
    dsh.wait_reply                       ← 这 399 字是 assistant/message
```

同时 `session_watch` 每 8 秒扫一遍所有绑定会话：

```python
if SUPPRESS.get(chat_key, 0) > 0:
    set_state(chat_key, sid, as_of)   # 抑制中：只推进基线，不转发
    continue
...
if as_of <= last:  continue
records = await dsh.page(sid, as_of)
# 把 assistant/message 收集起来 → onebot.send
```

**交接那一轮不在抑制里**，于是被当成「DSH 自己冒出来的话」转发出去。
`split_bubbles` 把 399 字切成 11 条。

`internal_turn` 一直是抑制的（`SUPPRESS[chat_key] += 1`），
只有 `build_handoff` 漏了 —— **因为它不走 `internal_turn`**。

---

## 三、为什么会误判成「桥开多了」

两个原因叠在一起，看起来非常像双开：

**① venv 的 python.exe 是两层**

```
21936  "D:\QQBot\AstrBot\.venv\Scripts\python.exe" bridge.py
         1 线程 / 1MB / 没有 socket           ← venv 启动器壳
27060  D:\QQBot\python\cpython-3.12\python.exe bridge.py
         3 线程 / 14MB / ESTABLISHED → 3001   ← 真正的解释器
```

`Get-CimInstance Win32_Process | Where CommandLine -like '*bridge.py*'`
会把这两个都列出来。看起来是两套，实际是一套的正常两层。

**判据是 socket，不是进程数**：

```powershell
Get-NetTCPConnection -State Established | Where-Object { $_.RemotePort -eq 3001 }
# → 只有一行
```

**② 时序也像一个「抢答」事故**

醒来时正好同时发生两件事：交接那一轮在跑、`split_bubbles` 在发。
日志顺序看起来像是「两个东西同时在往 QQ 写」，实际是同一进程里的两条协程。

---

## 四、修了什么

### 4.1 `build_handoff` 进 SUPPRESS

```python
SUPPRESS[chat_key] = SUPPRESS.get(chat_key, 0) + 1
try:
    ...写交接...
finally:
    # 基线推到她写完那一刻，否则抑制解除后那几条会被当作没转发过的再发一遍
    if state_entry(chat_key).get("sid") == sid:
        proj_after = await dsh.projections(sid)
        set_state(chat_key, sid, int(proj_after.get("asOfSeq") or 0))
    SUPPRESS[chat_key] = max(0, SUPPRESS.get(chat_key, 0) - 1)
```

**`finally` 里推基线这一步不能省。** 只加抑制不加推基线，
抑制一解除 `session_watch` 会看见 `as_of > last`，把那几条补发一遍 ——
只是延迟 8 秒，问题原样回来。

### 4.2 `_handle_wake_event` 占锁

```python
async with chat_lock(chat_key):
    await _wake_turn(dsh, onebot, chat_key, uid, text, silent=silent)
```

唤醒轮会换会话、注入交接、让她开口，中间十几秒。
不占锁的话，正好来一条消息就会插进去，两边同时改同一个会话。
这是**同时发现**的第二个洞（不是这次的直接原因，但是同类问题）。

---

## 五、怎么验

重启后看一眼有没有重复的连接（只有一行 = 一个桥）：

```powershell
Get-NetTCPConnection -State Established | Where RemotePort -eq 3001
```

然后等下一次唤醒轮换会话时，日志里应该**只有**：

```
交接已生成：xxx 字
唤醒轮换会话前写了交接：xxx 字
```

而**不应该**出现 `会话自主动转发 (private:…)`。
