# 把复盘交给主对话：实施方案

日期：2026-12-01
状态：**待实施**

> 前几轮我理解偏了 —— 一直在设计「复盘和主对话之间的交接通道」。
> 用户的实际意思是：**别再单开会话了，复盘就让主对话自己做。**

---

## 一、这个改动为什么成立（关键技术发现）

**复盘的「system」其实不是 system prompt。**

`service/tasks/profile.py`：

```python
prompt = (PROFILE_SYSTEM + "\n\n" + build_task_prompt(events, since, until))
result = run_session("profile", prompt, timeout=900, expect="ops")
```

`run_session` 只传了**一个位置参数**给 `dsh`：

```python
subprocess.run([DSH_EXE, ..., "--profile", PROFILE, prompt], ...)
```

**`PROFILE_SYSTEM` 是拼在 user 消息里的字符串，不是真正的 system prompt。**

**这意味着：主会话里跑完全一样** —— 把同样那段拼好的文字当 user 消息发进去即可。

### 而且主会话跑还有额外好处

```
review profile 的 system 只有人格（protocolEnabled: false）
主会话的 system 有人格 + 协议 + 工具

→ 她在主会话里做复盘，是在「完整的自己」的视角下做
→ 这恰好符合「复盘是她在看自己」，而不是「一个专门的复盘机器在看」
```

---

## 二、为什么这个方向对（用户的原话）

> 调高上下文的上限容纳 3 天的内容以及复盘的内容，三天到了就复盘然后换新，
> 这样不需要太多额外输入，该有的原话已经在上下文里了。

**复盘最贵的一步是「读证据」：**

```
现在  从 L3 事件窗口 + read_window 读原话
      toolBudget 24，一次跑 2~5 万字
```

**而在主会话里做，那些原话本来就在上下文里 —— 一次工具调用都不用。**

---

## 三、要做的事

### 3.1 复盘不再起子进程，改成主会话里跑一轮

**改 `service/tasks/*.py` 的 `run()`：**

```python
# 现在
result = run_session("profile", prompt, timeout=900, expect="ops")

# 改成
result = ipc_run_in_main("profile", prompt, expect="ops")
```

**`ipc_run_in_main` 怎么实现（两种）：**

```
甲  service 调 bridge 的 HTTP 端点，bridge 用 internal_turn 在主会话跑
    问题：bridge 现在没有 HTTP 服务端（查过，aiohttp.web 用量 0）

乙  bridge 主动来调（反转方向）
    bridge 定时器到点 → POST /task/profile（service 侧）
    service 返回拼好的 prompt
    bridge 用 internal_turn 在主会话跑
    bridge 把结果 POST 回 /task/profile/apply
```

**我倾向乙** —— bridge 本来就有定时器（autonomy_loop），
而且 `internal_turn` 已经在 bridge 里，不用给 bridge 加 HTTP 服务。

### 3.2 复盘提示词要加「（内部」前缀

**主会话 hooks 是开着的（`hooks: true`），会写 L0。**
`INTERNAL_HEAD` 只认「（内部」开头。

**四个 `PROFILE_SYSTEM` 现在都不是这个开头：**

```
profile        「你在维护「我眼中的主人」这份画像。」
relationship   「你在回看你和主人之间现在是什么样子。」
style          「你在调整自己「说话的方式」。」
review         「你在复盘自己的三节：偏好、价值取向、弱点。」
```

**改法：在拼 prompt 时加前缀，不改原文。**

```python
prompt = "（内部整理，不回复用户）\n\n" + PROFILE_SYSTEM + "\n\n" + task_prompt
```

### 3.3 要加锁

**复盘跑的时候如果主人正好在聊，会撞。**
`internal_turn` 里已经有 `SUPPRESS`，但**没有锁**。

**用 `chat_lock(chat_key)`（bridge 里已有）。**

### 3.4 复盘结果不走「交接」，直接生效

**这是本方案最大的简化：不需要任何交接通道。**

```
复盘在主会话里跑
  → 她改完 persona → 指纹变
  → 但她就知道改了什么（那是她自己刚做的）
  → 换会话时她自然会带进交接（现有的 HANDOFF_PROMPT）
```

**交接那三块（没完的事 / 说定的话 / 没回的那句）本来就够用，**
**她想写「我刚改了画像的这几条」就写，不想写也算 —— 因为她记得。**

### 3.5 触发：三天一次 + 预留线

**按用户的设想：**

```
正常聊，累积
  → 到 3 天（或窗口占 80%）→ 触发复盘
  → 复盘在主会话跑一轮（约 25K tok）
  → 复盘完 → 换新会话
```

**两个触发条件取先到的：**

```
甲  距上次复盘 >= 3 天
乙  窗口占用 >= 0.80 × 1M（839K）
```

### 3.6 但要注意：复盘会读很多工具吗

**在主会话里，证据已经在上下文里，所以不该再调 24 次工具。**

**提示词要改：**

```
现在  「要看某件事当时怎么说的，用 read_window 读原话
      （一次读不完就分几次，总共别超过 60000 字）」

改成  「这段对话里说过的都在上面，不用再读一遍。
      只有确实需要更早的记录，才用 search_events / read_window。」
```

**这样复盘从「24 次工具调用」变成「零到几次」。**

---

## 四、代价评估

### 4.1 复盘本身会占多少

```
复盘提示词      system 2,735 + task 2~4k ≈ 6,000 字 ≈ 4,000 tok
复盘输出        ops JSON，几百字
工具调用        改成「几乎不调」
                    ↓
合计             约 5,000 tok（原来 25,000）
```

**反而更省。**

### 4.2 但复盘会留在主会话里

```
那一轮的 user 消息（6,000 字）永久留在会话里
```

**然后马上换会话 —— 所以不占新会话。**

### 4.3 不再需要的东西

```
✗ review profile 的额外进程
✗ 复盘交接通道（不需要了）
✗ 从 L3 事件窗口重建证据
✗ 24 次工具调用
```

---

## 五、要你定的

```
一、触发用哪种：3 天 / 窗口 80% / 两个取先到？
二、四个复盘还保留各自的 profile 隔离吗
    （主会话的工具比 review 多得多，她能调 bili、能读写文件 —— 复盘时也这样，行吗？）
三、style / review 这两类「只出提案不直接改」的，也要在主会话跑吗
    （它们的产出是候选，等面板点应用；在主会话跑完还是要等面板）
```

**第三条我倾向：都跑在主会话，但提案类还是走面板。**

---

## 六、和之前几份文档的关系

```
review-main-gap.md              记录了两个缺口     → 本方案一并解决
review-handoff-flow.md          三级交接流程       → 不需要了
review-change-plan.md           加 reason + digest → 不需要了
why-not-main-review.md          三个障碍           → 第 1 条（撑爆）靠削减解决
                                                     第 2 条（冷眼）用户认为不重要
                                                     第 3 条（技术）发现 system 本来就是 user
```

**这几份文档留着做决策记录，但不按它们做。**
