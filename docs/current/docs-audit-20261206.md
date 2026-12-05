# 架构文档过时点审查

日期：2026-12-06
对应代码：`25af154`

审了 `docs/current/` 下五份「当前有效」的文档：
`architecture.md`、`flows.md`、`interface-contract.md`、
`session-channels.md`、`sysprompt-structure.md`。

---

## 一、已经改掉的（这次动手）

### 1.1 architecture.md

| 位置 | 原来 | 现在 |
|---|---|---|
| 版本头 | 2026-11-23 @ c2496eb | 2026-12-06 @ 25af154 |
| 端口 | `:3000 OneBot，收发消息` | HTTP 在 3000、WS 在 3001（两个都写着才找得到） |
| L0/L1/L3/L4 条数 | 1615 / 587 / 198 / 10 | 2545 / 775 / 225 / 18，并补了 L2 的 286 条「停产不清零」 |
| persona 表 | 「核心设定 + 画像 + 关系两节」 | 加实测字数（1169 / 2543 / 206 / 1421） |
| activity_log | 2379 行 | 3466 行 |
| 换会话触发 | 「三种情况」 | 「四种」，补了复盘循环那条和 `chat_handoff_ratio` |
| 桥接 | 123KB，「做」里没提复盘 | 3751 行 / 152KB，补了 `review_loop` |
| 服务内部分工 | 只有 server/memory_core/extractor… | 补 `task_config.py` 和 `api/routes/`(1128 行)，并写清拆分进度 |
| 第五节标题 | 「调度全在后端」 | 「调度分在两边」，拆成 5.1 scheduler / 5.2 bridge.review_loop |
| tick 表 | `_tick_review` 5 天 | 3 天，并标注四个已短路 |
| system prompt | 7293 = 28 + 1642 + 5623 | 28 + 2287 + 5339，写清为什么变 |
| 指纹 | 只说 `prompt_version` | 补 `prompt_code_sig()` 和它 12-01 加进来的 `cordis.patch.yml` |
| 工具 | 只列 4 个 | 20 个，分「读 / 写周边 / 表情 / 词库」，并写了 `/window` 带 mood |
| 已知问题 | 5 条 | 6 条（补 L3 出边只有 14 条、`_l3_digest` 的 mode 地雷） |
| 修掉清单 | 只有 11-23 那批 | 补 12-01~12-04 那批（注入瘦身 / 标题 / 复盘搬移 / 没发给他 / 交接泄漏） |

### 1.2 flows.md

- 版本头和日期改掉（2026-11-25 @ 9ad16e9 → 2026-12-06 @ 25af154）
- 第〇节「调度器只有一个」→「调度器现在有两个」，写清 12-01 那个例外
- L3 归并那段「找不到就退 legacy」→ **legacy 分支已删**，现在只能跳过
- tick 表补「已短路」标注
- 新增 2.2 节：四个复盘怎么跑（REVIEW_ORDER / ROTATE_AFTER / 三步链路）
- 「实际运行状态（11-23 快照）」加一句「周期已经变了」，避免有人当现状
- 三进程边界：桥接从「不调任何记忆维护端点」改成「只调 `/task/next` `/task/apply`」
- 端点→调用方那张表：`/task/*` 的调用方从 scheduler 换成 review_loop
- 三、聊天循环：补 `review_loop` 和 `session_watch` 的两个口子
- 六、工具：4 个 → 20 个
- 9.2「两个死函数」→「一个死函数」（另一个其实有调用）

### 1.3 interface-contract.md

- 版本头从「部分过时」改成「当前有效」
- 3.3 任务执行：从「一个 `/task/<name>`」改成三个端点（run / next / apply），
  补 `in_main` 开关表
- **删掉 `diary` 那一行** —— `TASKS` 里根本没有它，`schedule.diary.enabled`
  也是 false；它只有 `/input/diary` 配方和 `POST /diary` 那条写库路由
- 「一次人格复盘」整节重写：5 天 → 3 天，子进程 → 主对话三步
- recipe 表里 `review` 的「5 天窗口」→ 3 天

### 1.4 session-channels.md

- 「长期会话，150K 换一次」→「窗口 85% 换一次（约 891k）」
- 「review profile 一次性会话 | 四个复盘 | 跑完就丢」→ 改成「主对话里的一轮」
- 补：这么改之后「跑完就丢」的会话少了一整批，只剩 l3-shadow 和 bili-duty；
  代价是任务书留在主会话里，所以 review 跑完要换会话

---

## 二、查了但**不需要改**的

### 2.1 sysprompt-structure.md

版本停在 11-23，里面的 7293 字确实过时了。但它是**当时那件事的记录**
（「接口约定被拆成两段、结论是合成一段」），不是现状描述。
现状已经写进 architecture.md 第六节。**留着不动**，
不然两边各写一份，下次又不同步。

### 2.2 「六个职责边界」这个标题

原来是六个 `###` 小节吗？不是 —— 只有四个（桥接 / 插件 / 记忆服务 / 面板）。
标题写错了，这次改成「四个职责边界」。

### 2.3 `review_cfg()` 还是死函数

`bridge.py:1883`，零调用。`flows.md` 原来说「两个死函数」，
核对后只有一个（另一个被 `sticker_*` 那几个用了）。文档改了，代码没动 ——
删它要单独动一次，不急。

### 2.4 L3 的「15 条没有来源」

复述没错，但补一句更准的：**只有 14 条 L3 有出边**，
其余全靠 `derived_from` 的入边。所以查「这条事件从哪来」时不能只看
`parent_id = 这条`，要两个方向都看 —— 这一点原来没写。

---

## 三、这次审出来的**代码**问题（不是文档）

### 3.1 `_l3_digest` 的 mode 只判了 shadow

```python
mode = str(cfg.get("mode") or "legacy").strip().lower()
...
if mode == "shadow":
    ...
    return
# ← 没有 else。legacy 那个分支 11-23 删了
```

**如果 config 里的 mode 被改错**，这个方法会走完 `if` 直接落到函数末尾：
不写库、也不 `self._json()` —— HTTP 连接就那么挂着直到浏览器超时。
不报错、不落 trace，第二天面板上什么都看不到。

现在 config 是 `mode: shadow`，所以没触发。但默认值还是 `"legacy"`，
这就是个地雷：**谁把 mode 那一行删掉，归并就静默挂死。**

### 3.2 `/window` 的 limit 是分层的

`schema` 里，`limit=400` 是**每个 tier 各 400**，不是总数。
`tiers=L1,L0` 就是 L1 最多 400 + L0 最多 400。这个原来没写进文档，
看代码容易误会成 400 封顶。

---

## 四、还没解决的（照旧记着）

```
一、server.py 3479 行还在，api/routes/ 只拆出 1128 行
二、L4 的「约定 / 底线」没有自动来源（extract_rules 删了）
三、search_events 是模糊搜，会带进不相关结果（有意设计）
四、L3 归并单点，失败没有自动重试
五、人格三块重整（见 persona-three-blocks.md）只是想法，没动
```
