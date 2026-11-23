> 版本：2026-11-23
> 对应代码：plugins/dsh-remembers/app.mjs @ 4822268
> 状态：当前有效

# system prompt 现在的样子，以及接口约定该放哪

2026-11-23

## 一、现在 system prompt 里有什么

实测（`qqbot2` profile，7293 字）：

```
  preset 前缀                        28 字    「你在和人聊天。用自然的口气…」
  【QQ 接口约定】                  1642 字    气泡 + 三种标记 + mood/state
  <dsh-remembers source="persona">  5623 字    画像 + 设定 + 关系两节
```

**「【对话预检流程】」2026-11-23 关掉了**（独立插件 `dsh-conversation`）。
理由见 [architecture.md](architecture.md) 第六节：46 轮里只调了 5 次、
全是 action=answer，从没改变过行为。

**另外有两处不在 system 里，走 user 消息：**

```
  AGENTS.md（600 字）    source.kind = agent-instructions
  时间 / 运行时上下文      source.kind = time-context / runtime-context
```

## 二、问题：接口约定被拆成两段，而且互相矛盾

**同样的东西分在两处：**

```
system 里   【每轮最后两行】  mood / state 怎么写
user 里     AGENTS.md         meme 怎么标、气泡怎么分、输出结构
```

**而且两处的示例冲突：**

```
SELF_REPORT 的示例：
    主人：今天好累
    我：怎么了
    我：[[mood:有点心疼|照实说了]]

AGENTS.md 里写着：
    只写你要说的内容，不要写「主人：」「我：」这种前缀
```

**这个矛盾有实际后果**：她曾经照着 `SELF_REPORT` 的示例，把整段
`> 主人：… / > 我：…` 抄进正文，替主人编了一句台词，连标记一起发到了 QQ。

## 三、结论：合成一段，放进 system

**mood / state 和 meme / 气泡是同一类东西** —— 都是「这个接口怎么用」，
都是给她自己看的、不发出去的标记。它们不该分居两处。

合成后的结构：

```
【QQ 接口约定】                    ← 新的一段，唯一一处
  · 怎么发消息        多条短消息，每条一件事
  · 群聊昵称          系统加的，不是她写
  · [[meme:关键词]]   怎么写、不解释
  · 每轮最后两行      [[mood:实际|表现]] + [[state:...]]
  · 别写的东西        别写「主人：」「我：」，别替我写台词
  · 示例              纯正文 + 标记，不带任何前缀
```

**放 system 的理由：**

```
一、权重比 user 消息高
二、每轮都在，不依赖「文件变了才补一条」那个机制
三、不再需要「改 AGENTS.md 后要新会话才生效」这个坑
四、接口约定集中一处，不会再互相打架
```

## 四、改完之后 system 剩哪些

```
  preset 前缀                        28 字   不动
  【QQ 接口约定】                  1642 字    合并后的（含原 SELF_REPORT + AGENTS.md）
  <dsh-remembers source="persona">  5623 字    画像 + 设定 + 关系两节
```

**AGENTS.md 清空**，留一行说明内容已移到 system。

**实测总字数 7293 字。** 当时预估 6857，实际多了 —— 因为接口约定写得比
原 SELF_REPORT + AGENTS.md 更细（拆了小节、加了标记汇总表），
而且 persona 段里的画像/关系是自动重写的、长度会变。

**「【对话预检流程】」不在这张表里** —— 那个插件 2026-11-23 关掉了，
详见第一节。

## 五、要动的地方

```
plugins/dsh-remembers/app.mjs
  SELF_REPORT → QQ_PROTOCOL，内容扩成完整接口约定
  示例改成不带「主人：/我：」的纯正文形式

D:\QQBot\dshbot-workspace\AGENTS.md
  清空，留说明

config.json
  prompt_version +1（触发换会话）
```

## 六、顺带记一条待办

**L3 归并要带人格** —— 详见 `notes/l3-persona-todo.md`。

## 七、AGENTS.md 已清空

原 AGENTS.md 的内容（meme / 气泡 / 输出结构，600 字）已合进
system prompt 的【QQ 接口约定】段。

文件本身清空了，原因：

- `dsh-agent-instructions` 只要有内容就会注入成 user 消息，
  留一段「内容已移走」的说明反而是噪音 —— 她读到只会困惑该看哪里。
- 接口约定现在只有一处（system），不会再打架。

**以后往工作区放东西要注意**：AGENTS.md 为空时，
任何写进 `D:\QQBot\dshbot-workspace\AGENTS.md` 的内容都会被注入成
user 消息。接口类的放 system（`QQ_PROTOCOL`），别放这里。
