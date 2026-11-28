# autonomy 待解决的问题

日期：2026-11-28
状态：**记录，未全部动手**

> 刷 B 站的三条路里，`autonomy_round` 的流程是最好的：输入给的是她自己的
> 轨迹（L3 标题跨 4 天 + 看过的 BV + 推荐流），指令明说「别顺着上一个问题挖」，
> 所以 14 天 69 轮没重过一个主题。问题只在两处输入/输出没接上。

---

## 一、已解决的问题

### 1.1 重复的人格段（2026-11-28 已删）

**原来：**

```python
# round.py:95-97
prompt = (
    "（内部探索…）\n\n"
    + "以下是你自己。按它来决定你现在想知道什么：\n" + persona[:2000] + "\n\n"
    + "最近记得的事：\n" + recent_l3
    ...
)
```

**问题有两层：**

```
一、标签写「以下是你自己」，内容其实是主人画像（GET /persona 返回 4815 字）
二、system prompt 里两段都有（实测 7117 字，含主人画像 + 「我是谁」）
```

**所以既重复、又写错了对象。**

**已改：** 删掉那段，连带删掉 `deps.persona_text` 那次 `GET /persona`
（`round.py` 的 Deps 定义和 `bridge.py` 的注入一起清掉了）。

**净省约 2,000 字/轮。**

---

## 二、待解决的问题

### 2.1 autonomy 看不到最近对话

**现状：** `round.py:78` 读了一行，然后从没用过 —— 死变量。

```python
recent = deps.recent_text.get(chat_key, "")[:300]
```

**而且 `RECENT_TEXT` 本身也只存最后一条消息**（`bridge.py:1305`
`RECENT_TEXT[chat_key] = (text or "")[:500]`），不是最近几轮。

**后果：** 它选材完全靠「我是谁 + 我最近在想什么 + 我看过什么」。
好处是散（69 轮 69 个主题），坏处是接不上当天的事 —— 今晚 19:21 她在刷
「人类统一不爽行为」，而树树当天聊的是 AI 取代工作。

**方案：** 从 L0 读最近 3 轮对话，拼进 prompt（替换掉刚删的那段的位置）。

```python
# bridge.py 新增
def recent_dialogue(chat_key: str, turns: int = 3) -> str:
    """最近几轮对话（从 L0 读，不读会话）。"""
    # GET /memories?tier=L0&limit=6
    # 取最后 3 条「主人：」+ 3 条「我：」
```

**注意：** 别用那个死变量（只看最后一句，等于没看到上下文）。

**量：** ~15 行

### 2.2 普通对话会话看不到刷完的结果

**现状：**

```
activity_log(kind=bili)   ← 只给 proactive_say 用
L0(tags=bili)             ← 要等 L3 归并 + 召回才回到对话
```

**后果：** 她刷完一个视频，下一轮聊天时完全不记得。而那个视频的 summary
和 thought 就躺在 activity_log 里没人用。

**方案：** 仿照现有的 `note_last_said` / `take_last_said`：

```python
# bridge.py 新增
def note_bili_brief(chat_key, topic, summary, thought):
    BILI_BRIEF[chat_key] = {"ts": time.time(), "topic": topic,
                            "summary": summary, "thought": thought}

def take_bili_brief(chat_key, max_age=6*3600) -> str:
    info = BILI_BRIEF.pop(chat_key, None)      # 取走，只给一次
    ...
    return (f"（{stamp} 你自己刷到一个视频，讲的是{summary}。"
            f"当时你想的是：{thought}）")
```

**措辞要点：** 不能写「你跟他分享过」—— 她根本没发出去。
「你自己刷到」是事实，「分享过」是假的。

**挂载点：** `_process_locked` 拼提示词那里，和 `take_last_said()` 并列。

**量：** ~25 行

### 2.3 刷完的 L0 格式和「说出去的」一样

**现状：**

```
静默唤醒轮刷完    我：刷到条短片，正好接你下午说的那段…    ← 像发到 QQ 了
autonomy 刷完     我：刷了「马院数量与账单」…              ← 也一样
真正发出去的      我：血肠本身就没味…                      ← 这个才是真发出去
```

**三者格式上完全分不清。** 后果是她会以为自己分享过。

**方案：** 插件在写 L0 时区分（`（自己刷到的）…` vs `我：…`），
判据是 `state.internalTurn` 和白名单工具名（bili_*）。

**量：** ~15 行

### 2.4 autonomy 和静态唤醒轮会撞

**现状：**

```
autonomy_round   一天最多 8 轮（daily_max: 8），12-14 / 18-21 / 21-24 三档
静默唤醒轮        silentRatio 35%，一天 8~10 次唤醒
```

**两条都在刷，互不知道对方刷了什么**（`seen.json` 只有 autonomy 写）。

**方案：** 落地时二选一，或者统一 `seen`。

---

## 三、三个洞的共同点

**全都在「输入/输出的接口」上，不在流程逻辑上。**

```
autonomy 的选材逻辑     ✅ 不用改（69 轮 69 个主题已经证明）
输入少一样  → 补最近对话
输出缺一环  → 补 take_bili_brief
格式没区分  → 补 L0 前缀
```

**量合计约 55 行**，不 fork 插件、不新建工具、不动 DSH 会话机制。

---

## 四、之前那个大方案（`bili-browse-plan.md`）的关系

**那份是「新建一个 bili_browse 工具、起临时会话、返回结论」，约 350 行。**

**现在的判断是：不需要。** autonomy 的流程已经对了，补三个接口就行。

**那份文档留着做参考**（里面清了两个插件的读能力分工、工具超时约 60 秒、
`sessions` 服务 API 未知这些事实），但**不按那个做**。
