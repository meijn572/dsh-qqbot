# 复盘 → 主对话：改动计划

日期：2026-12-01
状态：**待实施**

---

## 一、目标（用户定的）

```
复盘结束
  → 复盘会话写一份「向主对话的交接」：改了什么、原因是什么
  → 主对话（换会话时）拿到它
  → 主对话再写自己的交接时，把它带进新会话
```

---

## 二、现状：四个复盘的产出结构

| 复盘 | 返回字段 | 单条有没有 reason |
|---|---|---|
| `profile` | `ops`（add/edit/drop/merge）+ `missed` + `ignored_ops` | **没有** |
| `relationship` | `ops` + `recent` + `changes` + `reason` | reason 是整批的，不是单条 |
| `style` | `bullets` + `changed` + `chars_before/after` | 无 ops |
| `review` | `added` + `by_target` + `duplicates` + `ignored_ops` | 有，`_clean_ops` 认 `reason` |

**所以「为什么改」这件事，现在只有 `review` 一条路有数据。**

---

## 三、要做三件事

### 3.1 让 profile 和 relationship 也有单条 reason

**改 prompt，让模型多给一个 `reason` 字段。**

```
profile 现在
  {"op":"add","group":"interest","text":"…"}

改成
  {"op":"add","group":"interest","text":"…","reason":"这次他说…"}
```

**注意：不能强制** —— 强制会让模型为了填 reason 而编。
**写成「能说清就给，说不清就空着」。**

**同时 `_clean_ops` 要收这个字段（现在直接丢掉了）。**

### 3.2 复盘跑完，产出一份给主对话的说明

**在 `service/review_runs.py` 里加一段（它已经在记每次复盘的结果）：**

```python
def digest(row: dict) -> str:
    """把一次复盘的变更写成给人看的一段。

    只有「真的改了东西」才产：ok=false / changed=false 都不产。
    """
```

**格式：**

```
11-30 22:00 画像复盘
  加：他最近在担心答辩（这次他说「怕做不完」）
  改：他喜欢许嵩的歌 → 他喜欢许嵩的歌，尤其《如果当时》那段戏腔
  删：爱熬夜（他现在 12 点前睡）
```

**存哪：** `review_runs` 已经在写 `review-runs.jsonl`。**digest 拼在同一个 record 里，加一个 `digest` 字段。**

### 3.3 bridge 换会话时把它拼进交接

**在 `build_handoff` 之后追加一节：**

```python
# bridge.py
async def review_digest_since(ts: float) -> str:
    """取上次换会话之后的复盘变更。"""
    # GET http://127.0.0.1:8081/review/runs
    # 挑 at > ts 且 changed=true 的
```

**新会话的交接里多一节：**

```
四、我最近被改过这些
11-30 22:00 画像复盘
  加：他最近在担心答辩（这次他说「怕做不完」）
  删：爱熬夜（他现在 12 点前睡）
```

**`ts` 从哪来：** 存在 `STATE_FILE` 里，每次换会话时更新。

---

## 四、这次改动比「跑在主会话」好在哪

**用户问过：既然复盘后要换会话，为什么不在主会话做复盘。**

**对比：**

| | 跑在主会话 | 独立会话 + 交接 |
|---|---|---|
| 上下文 | 撑爆（24 次工具调用 ≈ 2~5 万字） | 不占 |
| 冷眼 | 带着刚聊完的热乎劲改画像 | 隔开 |
| 技术 | 撞锁 / 没法 fork / 没法删会话 | 现成的 |
| **变更可见** | ✅ 天然在上下文里 | **要补通道（本计划）** |

**本计划就是补那个通道，代价约 80 行。**

---

## 五、实施顺序

```
1  service/tasks/profile.py + relationship.py   收 reason 字段（含 prompt）
2  service/review_runs.py                        加 digest
3  service/api/routes/read.py                    加 /review/changes
4  bridge.py                                     build_handoff 后追加第四节
5  bridge.py                                     记 last_review_handoff_ts
```

---

## 六、要你定的

```
一、profile / relationship 的 reason 是「能给就给，不强求」还是「必须给」？
    （我建议不强求 —— 强求会让她编）
二、style / review 的提案（还没应用的）要不要也进交接？
    （我建议不进 —— 没生效的东西告诉她只会让她混乱）
三、digest 保留多久？只给「上次换会话之后」的，还是最近 3 天？
```
