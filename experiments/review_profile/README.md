# review profile（一次性会话跑复盘）

四个复盘（画像 / 风格 / 关系 / 人格复盘）和以后的 L3 归并都跑在这个 profile 上。
后端起一个 headless 会话，给它一段任务书，它自己用 `read_window` 读窗口、
自己找证据、最后输出一个 JSON。

## 怎么装

```powershell
# 1. 两个文件拷到 profile 目录
Copy-Item experiments\review_profile\* C:\Users\12152\.dsh-qqbot\profiles\review\ -Force

# 2. node_modules 用 junction 指到共享的那份（所有 profile 共用一套插件）
cmd /c mklink /J C:\Users\12152\.dsh-qqbot\profiles\review\node_modules `
             C:\Users\12152\.dsh-qqbot\profiles\qqbot2\node_modules
```

## 工具为什么只有 9 个

原来这个 profile 拿到 **33 个工具，光定义就 19,467 字**（约 11,700 token），
其中 22 个是聊天/表情/词库用的。现在：

```text
关掉 6 个 DSH 插件（id 是一个个试出来的）
  tool-workflow  tool-todo  tool-goal  plan-mode
  subagent       tool-working-directory

dsh-remembers 只注册 9 个
  read_window  search_events  read_event  search_quotes  search_segments
  list_open_threads  get_open_thread  read_diary  read_activities
```

结果：**9 个工具 / 3,333 字**，省下 16,134 字。

## 三个坑

```text
1  dsh-remembers 的 toolAllow 是 2026-11-24 新加的配置（app.mjs 里包了一层
   registerTool）。空 = 全注册，所以 qqbot2 不受影响。

2  猜插件 id 时别写 `agent` —— 那条是 fatal，整个 profile 起不来
   （报错说 agent 不能禁用）。`subagent` 才是对的。

3  起会话偶发 EPERM（写 profile 的 cordis.yml 被短暂占用），
   session_run 里重试三次。更根本的一条：起会话的进程必须是 Medium 完整性级别，
   记忆服务的 venv python 在那个目录下继承的是 Low，那会一直 EPERM ——
   详见 docs/archive/plan-offline-sessions.md 第六之二节。
```
