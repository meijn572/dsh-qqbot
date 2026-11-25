# 文档地图

> 版本：2026-11-25
> 对应代码：`service/server.py` @ `4822268`

三个目录，按「这份文档会不会随代码变」分：

```
current/   描述现在的系统是什么样 —— 代码一变就要改
guides/    某个功能怎么用 —— 改动少，看功能本身
archive/   历史记录 —— 不改了，查旧决策时看
```

---

## current/ —— 当前有效

| 文档 | 讲什么 | 状态 |
|---|---|---|
| [architecture.md](current/architecture.md) | **现在的系统长什么样**：四个进程、四层记忆、一条消息的路径 | ✅ 2026-11-23 |
| [flows.md](current/flows.md) | 所有流程：记忆管线、调度器、聊天循环 | ✅ 2026-11-23 |
| [architecture-three-tiers.md](current/architecture-three-tiers.md) | 三块架构（人格 / 记忆 / 关系） | ✅ 08 天前 |
| [interface-contract.md](current/interface-contract.md) | 谁调谁、传什么、返回什么 | ⚠ 接口分类要更新 |
| [sysprompt-structure.md](current/sysprompt-structure.md) | system prompt 由哪几段组成 | ✅ 2026-11-23 |
| [memory-writing.md](current/memory-writing.md) | L1 / L3 怎么写 | ⚠ 要更新 |
| [body-state.md](current/body-state.md) | 身体三条轴：疲劳 / 精神头 / 性欲，以及注入的那张表 | ⚠ 方案，未实现 |
| [marker-checklist.md](current/marker-checklist.md) | 加一个新标记要改哪七处 | ✅ 2026-11-26 |
| [review-ops.md](current/review-ops.md) | 四个复盘怎么表达改动（增删改合并）、出错怎么看见 | ✅ 2026-11-25 |
| [model-facing-language.md](current/model-facing-language.md) | 设计原则：模型看自然语言，存储看结构 | ✅ |
| [open-source.md](current/open-source.md) | 公开与第三方依赖说明 | ✅ |

---

## guides/ —— 功能手册

**记忆相关**

- [reviews.md](guides/reviews.md) 复盘与合并
- [diary.md](guides/diary.md) 日记
- [notebook.md](guides/notebook.md) 小本子

**人格相关**

- [persona-layers.md](guides/persona-layers.md) 人格分层
- [relationship.md](guides/relationship.md) 关系与亲密度
- [emotion.md](guides/emotion.md) 情绪与关系指标
- [emotion-layers.md](guides/emotion-layers.md) 情绪分层

**对话相关**

- [proactive.md](guides/proactive.md) 主动说
- [prompt-audit.md](guides/prompt-audit.md) 提示词盘点
- [reference-daily-prompts.md](guides/reference-daily-prompts.md) 日常向提示词摘录

**外部内容**

- [stickers.md](guides/stickers.md) 表情包系统
- [sticker-metadata.md](guides/sticker-metadata.md) 表情元数据与定时复盘
- [lexicon.md](guides/lexicon.md) 词库系统
- [bili-insights.md](guides/bili-insights.md) B 站视频与复盘感悟

---

## archive/ —— 历史记录

**架构演进**

- `architecture.md` 最早的架构说明，被 three-tiers 取代
- `architecture-current.md` 2026-11-11 的现状记录（2658 行），已不代表当前
- `memory-layers.md` 记忆分层（L2 已退役）

**计划与复盘**

- `refactor-plan.md` / `refactor-plan-2026-11.md` / `plan.md` 三份整改计划
- `plan-offline-sessions.md` 四个复盘改一次性会话（2026-11-24，计划中）
- [removed.md](archive/removed.md) **删掉的东西**：为什么删、删了什么（任务 / 预检 / 回灌 / ask_him 消费方）
- `refactor-summary.md` 整改总结
- `open-questions.md` 当时没想清的问题
- `persona-refactor.md` 人格重构记录

**已失效的设计**

- `extraction-rules.md` 提取规则 —— `extract_rules` 已删（零调用）
- `l3-lifecycle.md` L3 生命周期 —— `mark_lifecycle` 的 L3 机械规则已删
- `forgetting.md` 忘记机制 —— 描述的是旧设计
- `workflows.md` 工作流与记忆逻辑（旧）
- `l3-persona-todo.md` 待办：做完了
- `README.md` 旧文档地图
- `AGENTS.md.bak` 空备份

---

## 怎么维护

**改代码时判断：**

```
改了流程 / 调度 / 接口     → 更新 current/ 里对应的
改了某个功能的用法          → 更新 guides/ 里对应的
在写计划、复盘、临时方案    → 放 archive/，一开始就标明日期和状态
```

**每份 current 文档开头写清三行：**

```markdown
> 版本：2026-11-23
> 对应代码：service/server.py @ <commit>
> 状态：当前有效 / 部分过时（哪部分）
```

**这样下次看的时候能立刻判断该不该信。**
