# 能加回什么工具

日期：2026-11-30

> 前提：工具定义每轮吃缓存命中，省不了多少钱。
> 所以问题不是「省字」，而是「加回来有没有用」。

---

## 被关掉的 12 个，逐个判

| 包 | 注册的工具 | 她历史用过 | 建议 | 理由 |
|---|---|---|---|---|
| `tool-fs` | `read` `write` `edit` `read_image` | read 47 / read_image 75 / write 0 / edit 0 | **加** | 读她真在用（看日志、看表情图）；写只限工作区 |
| `tool-fs-search` | `glob` `grep` | glob 4 / grep 5 | **加** | 搜文件，配套 tool-fs |
| `tool-pwsh` | `pwsh` | 10 次 | **不加** | 任意命令 = 绕过一切限制，唯一的口子 |
| `tool-bash` | `bash` | 0 次 | **不加** | 同上，而且 Windows 上本来就没用 |
| `tool-jobs` | `job_list` `job_output` `job_kill` | 1 / 0 / 0 | **不加** | `bili_transcribe` 已有 job 两步走，够用 |
| `tool-schedule` | `schedule_create` / `delete` / `list` / `update` | 0 次 | **不加** | autonomy 定时在 bridge 侧，工具层重复 |
| `tool-skill` | `skill` | 1 次 | **不加** | 读 skill 文件 = 等于开文件读，用 tool-fs 就够了 |
| `tool-goal` | `create_goal` `get_goal` `update_goal` | 0 次 | **不加** | 写代码/长任务的流程，聊天用不上 |
| `tool-ask-user` | `ask_user_question` | 0 次 | **不加** | QQ 里问就是用文字问，没区别 |
| `tool-todo` | `todo_write` | 0 次 | **不加** | 聊天场景用不上 |
| `tool-present` | `present` | 0 次 | **不加** | QQ 发不了文件卡片 |
| `tool-web` | `web_fetch` `web_search` | 37 / 32 次 | **已经在用** | 没被关（patch 里只是重配了 workDir） |

---

## 结论：加两个

```yaml
- id: tool-fs
  name: '@deepseek-ai/dsh-tool-fs'
  disabled: false

- id: tool-fs-search
  name: '@deepseek-ai/dsh-tool-fs-search'
  disabled: false
```

**净增 6 个工具，约 2,000 字定义。**

---

## 加回来的实际价值

### `read` / `read_image`

```
read        47 次（历史）
read_image  75 次（历史）
```

**`read_image` 是最有用的** —— 她收到图、发表情包都要看图。
现在的 tool-fs 关着，那 75 次是怎么来的？

**要确认：** 那 75 次可能是早期还开着的时候，或者 `read_image` 由别的插件提供。
如果现在没有替代，那她看图的路径是断的。

### `glob` / `grep`

```
glob   4 次
grep   5 次
```

**不多，但搜文件是她自主浏览的前提。** 现在她想找"那个配置在哪"只能问主人。

### 不建议加的 `write` / `edit`

```
write  0 次
edit   0 次
```

**加了也不会用。** 但 `tool-fs` 是一个包，拆不开 —— 要 read 就得连 write 一起开。

**风险：** 她能改工作区里的文件。沙箱限住写范围，但错了会影响主工程。

**权衡：** 她历史上 write 0 次、edit 0 次，说明她自己也不会乱写。而且工作区是
`D:\QQBot\dshbot-workspace`，不是主工程目录。

---

## 要先确认的一件事

**`read` / `read_image` 现在到底有没有？**

```
上一轮列出的 38 个工具里没有 read / read_image
但历史调用记录里有 47 + 75 次
```

**两种可能：**

```
一、那些调用发生在 tool-fs 关掉之前
二、有别的插件提供了同名工具，只是没在 request/header 里出现
```

**要先查清楚，否则可能加了个重复的。**
