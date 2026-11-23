# 文档地图

只保留三类：

```text
1. 目标框架与工作流
2. 历史改动
3. 当前改动计划
```

---

## 1. 目标框架与工作流

### 1.1 总览

- [当前架构与待办](architecture-current.md)
- [架构说明](architecture.md)
- [工作流与记忆逻辑](workflows.md)

### 1.2 记忆

- [记忆分层](memory-layers.md)
- [L1/L3 写法与例子](../current/memory-writing.md)
- [L3 生命周期与合并](l3-lifecycle.md)
- [忘记机制](forgetting.md)
- [提取规则](extraction-rules.md)
- [复盘与合并](../guides/reviews.md)
- [模型层自然语言原则](../current/model-facing-language.md)
- [提示词规则与范例盘点](../guides/prompt-audit.md)

### 1.3 人格

- [人格分层](../guides/persona-layers.md)
- [人格与情绪重构](persona-refactor.md)

### 1.4 情绪与日记

- [情绪与关系指标](../guides/emotion.md)
- [关系与亲密度](../guides/relationship.md)
- [情绪分层](../guides/emotion-layers.md)
- [日记](../guides/diary.md)

### 1.5 对话与表达

- [对话预检](../guides/conversation-preflight.md)
- [主动说](../guides/proactive.md)
- [B 站视频与复盘感悟](../guides/bili-insights.md)
- [小本子](../guides/notebook.md)
- [表情包系统](../guides/stickers.md)
- [表情元数据与离线复盘](../guides/sticker-metadata.md)
- [词库系统](../guides/lexicon.md)

### 1.6 外部依赖

- [开源与第三方依赖](../current/open-source.md)
- [第三方版权/许可证](../../THIRD_PARTY.md)

---

## 2. 历史改动

- [重构计划与阶段记录](refactor-plan.md)
- [重构总结](refactor-summary.md)
- [论文素材：观察、决策、原始数据](README.md)

历史文档只记录当时为什么这么改，不代表现在的目标。

---

## 3. 当前改动计划

- [当前改动计划](plan.md)
- [未解决问题](open-questions.md)

当前计划只放：

```text
还没做的
正在做的
做完待验证的
```

未解决问题单独放：

```text
还没定
还没做
需要观察
```

---

## 维护规则

```text
目标框架：写“应该是什么样”
工作流：写“现在怎么跑”
历史改动：写“当时为什么改”
当前计划：写“接下来做什么”
```

不要把这四类混在同一篇里。
