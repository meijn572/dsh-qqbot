# 复盘 → 主对话，两个方向的沟通缺口

日期：2026-12-01

---

## 一、你说的两个问题

```
甲  主对话不知道每次复盘产出新增了哪些、理由是什么
    —— 因为复盘产出后直接换新会话

乙  复盘也看不到主对话可能有想叮嘱的东西
```

**这两条是同一个问题的两面：复盘会话和主对话是两套独立上下文，中间没有通道。**

---

## 二、现状（已核实）

### 2.1 复盘怎么跑

`service/session_run.py`：

```python
PROFILE = "review"
DSH_EXE = r"D:\ds_harness\DeepSeek Harness.exe"
```

**用 `subprocess` 启动 `--profile review` 的一次性 headless 会话。跑完进程退出，会话丢弃。**

### 2.2 产出落哪

| 复盘 | 产出 | 去向 |
|---|---|---|
| `profile` | 画像 ops | 直接改 persona |
| `relationship` | 关系 ops | `apply_relationship_ops` 直接写 |
| `style` | 风格提案 | `style-proposal.json`，等面板点应用 |
| `review` | 候选 ops | `review-proposals.json`，等面板点应用 |

### 2.3 为什么复盘后必须换会话（这是机制，不是缺陷）

`bridge.py` 的 `persona_fingerprint`：

```python
data = await cmem_call("GET", "/persona")
raw = json.dumps({
    "constitution": ...,
    "user_profile": ...,
    "relationship": rel_text,
    "prompt_version": ...,
    "prompt_code": prompt_code_sig(),
})
```

**`user_profile` 和 `relationship` 都在指纹里。复盘一改，指纹就变，下一次对话就会自动换会话。**

**这个机制不能取消** —— 注释里写得很清楚：persona 是 system prompt 的一段，
它变了 DSH 会往会话历史插一条 system 消息，而 DeepSeek 只接受
「user 之后、assistant 之前」的 system 更新，插错位置会让会话**永久非法**。

---

## 三、缺口甲：主对话不知道复盘改了什么

### 3.1 现在的样子

```
复盘改 persona → 指纹变 → 换会话 → 新 system prompt 生效
                                ↓
                    她只知道"我变了"，不知道"哪里变了、为什么变"
```

**换会话时唯一的说明是交接（handoff），它写的是：**

```
一、没完的事
二、刚说定的话
三、还没回他那句
```

**完全不提「你的画像刚多了这几条」。**

### 3.2 改法

**每次复盘跑完，把 changed 的 ops 摘要记下来，换会话时拼进交接。**

```python
# bridge.py 新增
REVIEW_CHANGES: dict[str, list[dict]] = {}   # chat_key → 待播报的变更

def note_review_changes(chat_key, task, ops_summary):
    """复盘改了 persona，记一条等换会话时播报。"""
    REVIEW_CHANGES.setdefault(chat_key, []).append({
        "ts": time.time(), "task": task, "summary": ops_summary,
    })

def take_review_changes(chat_key, max_items=6) -> str:
    """取走未播报的变更，拼成交接里的一节。"""
    items = REVIEW_CHANGES.pop(chat_key, None) or []
    ...
    return "四、我最近被改过这些\n" + "\n".join(...)
```

**接进 `build_handoff` 的结果里** —— 换会话时自动带上。

**成本：约 40 行**（含从 service 侧拿 ops 摘要）。

### 3.3 一个问题

**复盘是 service 侧跑的，bridge 不知道它改了啥。**

两条路：

```
甲  service 跑完调 bridge 的一个新端点，把变更推过去
乙  bridge 换会话时反过来问 service「最近有哪些复盘改了 persona」
```

**乙更简单** —— 不用新端点，`/memories` 旁边加一个 `/review/changes` 就行，
而且能顺便覆盖「bridge 重启过」的情况。

---

## 四、缺口乙：复盘看不到主对话想叮嘱的

### 4.1 现在的样子

```
复盘会话的输入 = L3 事件 + 任务书 + 现有画像
```

**没有「主人最近说过什么关于复盘的话」这一项。**

### 4.2 改法

**复用 `LAST_SAID` 那个模式（内存 dict + 一次性取走）：**

```python
REVIEW_NOTES: dict[str, list[str]] = {}   # 主人对复盘的叮嘱

def note_review_note(chat_key, text):
    """主对话里说了"下次复盘…"，记下来。"""
```

**触发方式有两种：**

```
甲  她自己判断——协议里加一句「对复盘的叮嘱，用 [[review-note:...]] 标记」
    好处：自然
    坏处：多一个标记要维护（marker-checklist 已经记了七处要改）

乙  主人明说——他直接在 QQ 上说「下次复盘别动感情那几条」，
    让插件按关键词识别
    坏处：不可靠
```

**我倾向甲，但要注意成本** —— 加标记要改七处（见 marker-checklist.md）。

### 4.3 一个更省的替代

**不加新标记，改用现有的 `write_note`：**

```
她想叮嘱复盘 → 写一条便签
复盘跑的时候 → inputs 里把最近 24h 的便签也读进去
```

**零新机制。** 而且她本来就会写便签（53 次）。

**但要有约定** —— 协议里说一句「想叮嘱将来的复盘，就写成便签」，
复盘的任务书里说一句「最近便签里如果有对复盘的叮嘱，照它办」。

---

## 五、建议

### 甲（先做）

**服务端加 `/review/changes`，bridge 换会话时把它拼进交接第四节。**

```
看到的效果：换会话后她知道"我的画像刚被加了三条，理由是这几件事"
成本：约 40 行
```

### 乙（后做，或者不动）

**用 `write_note` + 复盘读便签，不加新标记。**

```
成本：协议一句话 + 复盘任务书一句话
```

**理由：** 加标记要改七处，而且她对这个标记的使用频率预计很低。
用便签这条路零成本，已经有的东西。

---

## 六、要你定的

```
一、甲做不做？（换会话时告诉她"被改了什么"）
二、乙用哪种？（新标记 / 复用便签 / 不做）
三、变更摘要要多详细？
    甲  一句话：「画像新增 3 条，删掉 1 条」
    乙  逐条列出：「+ 他最近在担心答辩」「- 爱熬夜」
```

**我倾向：甲做，乙用便签，摘要用逐条列出（她要能对上"为什么"）。**
