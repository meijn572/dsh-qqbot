# 计划：四个复盘改成一次性会话（后面把 L3 也搬进来）

> 起于 2026-11-24
> 状态：**计划中，未开工**
> 前置结论：一次性会话比单次调用更适合「要从一堆原话里自己找证据」的活

---

## 一、为什么改

现在四个复盘都是一次模型调用：后端把素材拼好塞进 user 消息，模型读一遍输出 JSON。

| 任务 | 输入 | prompt token | 耗时 |
|---|---|---|---|
| 画像 profile | 9646 字 | 7886 | 几秒 |
| 风格 style | 20376 字 | 13484 | 几秒 |
| 关系 relationship | 12089 字 | 9142 | 几秒 |
| 人格复盘 review | 7714 字 | 5772 | 几秒 |

**问题不在慢，在「给什么读什么」**——素材是 `inputs.py` 的配方预先筛好的，
模型没有选择权。L3 的对照已经把差别量出来了：

```text
单次调用 3 条   409 / 340 / 45 字   最长那条 7 处「他说…我说…」，成了当天纪要
一次性会话 4 条  218 / 209 / 169 / 137 字   每条一个场面，都留原话，都写了自己拿不准的地方
```

**差别不在模型，在谁决定读什么。**

## 二、实测过的事实（都是这台机器上的数）

```text
起一个一次性会话        普通进程里 4 秒起来（trivial 提示词）
L3 影子一次真实归并     1.1–1.6 分钟、4–5 步、7–9 次工具调用、输出 4–7KB
qqbot2 起不了           没装 dsh-headless，位置参数直接报 too many arguments
profiles 的 node_modules 全是链接   → 插件代码三处是同一份，只有配置能按 profile 区分
l3-shadow 的 personaEnabled 实际是 true（开头注释写的 false 已过时）
```

## 三、目标形态

```text
profiles/qqbot2      聊天（长驻，60773）
profiles/review      一次性会话：四个复盘 + （阶段 3）L3 归并
profiles/l3-shadow   阶段 3 结束后删除
```

`review` 这个 profile：

```yaml
bundles          @deepseek-ai/dsh-base + @deepseek-ai/dsh-headless + dsh-remembers
模型             deepseek-official / deepseek-flash
关掉             credentials / authorization / deepseek-account
                 tool-bash / tool-pwsh / tool-jobs / jobs
                 tool-fs / tool-fs-search / tool-web / skill / tool-subagent
dsh-remembers    personaEnabled: true      用她的口吻复盘自己
                 protocolEnabled: false    不给 QQ 发消息格式，纯噪音
                 hooks: false              不注入召回、不写 L0
                 extract: false
                 toolBudget: 24            比 L3 的 16 多（复盘要读更多）
```

**profile 只有两个文件**（`package.json` + `cordis.patch.yml`），
`node_modules` 是所有 profile 共用的链接，不用拷插件。

---

## 四、阶段

### 阶段 0 — 建 `review` profile（半小时）

```
1. profiles/review/package.json      bundles 三条
2. profiles/review/cordis.patch.yml  从 l3-shadow 抄，改三处：
                                     · toolBudget 16 → 24
                                     · 开头那句「personaEnabled: false」删掉（早就不对）
                                     · 标题/注释按 review 的用途重写
```

**验收**：起一次空会话，确认

```
system prompt 里有人格段（约 5600 字）、没有【QQ 接口约定】
工具只有记忆那几个：read_window / search_events / read_event / write_note …
跑完不产生 L0
```

### 阶段 1 — 拿「风格」试点

选它的原因：素材最多（20K 字）、最受「读什么」影响，最容易看出换不换得值。

```
1. 新增 service/session_run.py
   · 拼命令：DSH_EXE --expose-internals CLI --profile review <prompt>
   · env：DSH_HOME、ELECTRON_RUN_AS_NODE、PYTHONUTF8、DEEPSEEK_API_KEY
   · 超时 600s；原始输出落 runtime/review/raw-<task>-<时间>.log
   · 从尾部抠最后一个合法 JSON（照 experiments/l3_shadow/run.py 的 extract_json）

2. prompts/style 从「SYSTEM + 素材函数」改成「任务书」
   = 现有 STYLE_SYSTEM 原文（那段本来就是「你怎么想」，不用重写）
   + 【当前风格】后端把这一段贴进来
   + 【本次窗口】截止到 X、往回 N 天，用 read_window(since=…, until=…)
   + 输出契约（沿用现在的 {"style":"…","reason":"…"}）

3. tasks/style.py：sess.turn(llm, SYSTEM, user) → session_run("style", prompt)
   校验、提议落盘、meta.last_run 全部不动
```

**验收**：

```
JSON 合法、长度 120–600、4–14 条
产出里能看到它自己去搜了证据（不是只读了开头）
和旧的一次调用摆一起：谁写得更像「她认下的」
```

### 阶段 2 — 另外三个

顺序：`relationship` → `profile` → `review`（人格复盘放最后，单独评审）。

每个都是同一套：

```
dry_run 跑一轮 → 看产出 → 和旧的比 → 上调度
```

**人格复盘单独看一件事**：它改的是她自己那份提示词，作为她来复盘自己会不会护短。
如果候选明显在给自己找台阶，单独处理（复制一个 persona 关掉的 profile 就行，很便宜）。

### 阶段 3 — 把 L3 搬进 `review`，删掉 Windows 任务

L3 现在已经转正了（`/l3/digest` 读的就是每天 05:40 影子写出来的 JSON），
但那个链路上还挂着一个 Windows 计划任务和一个独立 profile。

```
1. experiments/l3_shadow/prompt.md → service/prompts/l3.md
2. run.py 的启动逻辑并进 session_run.py（多传一个 CMEM_AS_OF）
3. _l3_digest 改成：起会话（as_of=06:00）→ 拿到 JSON → 走原来的 ingest
4. 删 Windows 计划任务 QQBot_L3Shadow
5. 删 profiles/l3-shadow、删 experiments/l3_shadow 的 runner
```

**两个约束不能丢**：

```text
· as_of 定格 —— 会话看到的是「截止 06:00 之前就存在」的记忆，
  否则它会看见这轮刚写进去的事件，等于拿答案对答案
· 先读后写 —— 现在靠 05:40 / 06:00 的二十分钟错开保证；
  改成同一 tick 内「先起会话读、再 ingest 写」，语义等价，可以不用错开
```

---

## 五、几个定死的设计

```text
结果怎么回来     stdout + 每个任务一个 JSON 契约（和 L3 同构）
                 解析失败 = 报错，不写 last_run（别把「跑坏了」当成「没有变化」）
窗口             后端算 since/until，写进提示词；会话自己用 read_window 读
当前文本         画像四节 / 风格 / 关系两节 / 人格三节由后端贴进提示词
                 （会话没有「读人格」的工具，也不需要）
落库与校验       全不动：长度、条数、太像就不改、写 proposal 文件、改画像
调度             仍在后端 scheduler，不新增 Windows 任务
并发             每个 task 一把锁，串行；超时 600s
失败             写 meta + 面板异常栏（沿用现有那套）
```

## 六、风险

```text
一、人格复盘护短             阶段 2 末尾单独看，不对就拆 profile
二、输出格式坏               影子那边已经躺了 6 个 FAILED-*.json，
                             所以解析失败必须显式报错，不能静默成空结果
三、延迟                     每次 1–2 分钟，多一个进程（Electron 以 node 模式跑）
四、插件是共享链接           改插件代码会影响所有 profile —— 只能动配置
五、提示词变长               人格 5.6K + 任务书，靠前缀缓存；
                             所以 system 侧要稳定，素材放 user 侧
```

## 六之二、踩到的坑：完整性级别（2026-11-24 已解）

起会话一直报 `EPERM: open profiles\review\cordis.yml`，查下来不是权限配置：

```text
C:\Users\12152\.dsh-qqbot                        Mandatory Label\Low (OI)(CI)(NW)
  └ reminders-service\.venv-win\Scripts\python.exe   继承 Low
        → 它起的任何进程都是 Low → 写不了 Medium 标记的 profiles\*
```

**当初「服务进程起不来 dsh」的判断是对的，但原因是进程级别，不是文件权限。**

解法：

```powershell
icacls C:\Users\12152\.dsh-qqbot\remembers-service\.venv-win\Scripts\python.exe /setintegritylevel Medium
```

只改这个 exe 就够（进程级别看镜像文件，不看 venv 里别的 dll）。
改完**必须重启记忆服务** —— 级别在进程启动时就定了。

⚠ 重建 venv 会让 `python.exe` 重新继承 Low，这个坑会再来一次。

## 六之三、工具太多（2026-11-24 已砍）

第一次跑通后看会话的工具清单：**33 个，光定义 19,467 字（约 11,700 token）**，
比人格（5,623 字）还贵。分类：

```text
复盘真用得上      7 个   2,708 字   read_window / search_events / read_event
                                   search_quotes / search_segments / 两个 thread
聊天用、复盘不用   7 个   2,341 字   写便签 / 派任务 / 记约定 / 活动 / 日记
表情包、词库      8 个   4,343 字   sticker_* / learn_* / lexicon_*
DSH 自带的 agent 11 个  10,075 字   workflow 3,475 单它一个顶半个人格
```

砍完：**9 个 / 3,333 字**，省 16,134 字。

怎么砍的：

```text
dsh-remembers  加 toolAllow 配置（app.mjs 里把 registerTool 包一层）
               空 = 全注册，所以 qqbot2 不受影响
DSH 插件       一个个试 id —— 关掉 tool-workflow / tool-todo / tool-goal /
               plan-mode / subagent / tool-working-directory
```

⚠ **`agent` 这个 id 是 fatal**，写了整个 profile 起不来。正确的是 `subagent`。

## 七、不做的

```text
· 不动 qqbot2
· 不动 inputs.py（先留着当「该看哪些东西」的参考，跑通再决定退不退役）
· 不新增任何 Windows 计划任务（阶段 3 反而是删一个）
```

## 八、回滚

每个阶段单独提交。哪个阶段不对，`git revert` 那一个提交就回到单次调用，
数据不受影响（落库逻辑没动）。
