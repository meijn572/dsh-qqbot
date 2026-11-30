# 工具清单现状

日期：2026-11-30

---

## 现在实际给模型的：38 个工具，14,656 字定义

### 插件自带（dsh-remembers，24 个）

```
记忆/查询       search_events  search_quotes  search_segments  read_event
                read_window    list_open_threads  get_open_thread
                read_diary     read_activities
便签/活动       write_note     set_my_activity
表情            find_meme      learn_meme      mark_meme_used
                sticker_lookup sticker_meta
词库            learn_word     lexicon_lookup  lexicon_search
关系            remember_agreement
```

### bili-scroll（14 个）

```
bili_search   bili_subtitle  bili_comments  bili_danmaku
bili_cover    bili_frames    bili_transcribe
bili_reply    bili_run       bili_config    bili_setup
bili_status   bili_whoami    bili_login_start  bili_login_poll
```

### bili-watch（1 个，2,726 字）

```
bili_watch    ← 一个工具包了 13 个命令
```

### DSH 自带（3 个）

```
web_search        web_fetch        working_directory
```

---

## 被关掉的 DSH 工具（patch 里 disabled: true）

```
tool-pwsh            命令执行
tool-fs              文件读写
tool-fs-search       全局搜文件
tool-jobs            后台任务
tool-schedule        定时提醒
tool-skill           技能
tool-goal            目标
planning / plan-mode 计划模式
tool-ask-user        问她问题
tool-todo            待办清单
present              文件卡片
tool-plugin-manager  插件管理
tool-plugin-market   插件市场
delegation           委派
```

**保留没关的：** `tool-subagent` / `tool-subagent-fork` / `tool-subagent-control` / `tool-workflow` / `tool-web`

**但实际没出现在工具列表里** —— 因为 `delegation: disabled: true` 把整块关了。

---

## 判断：少不少

**要看用途。** 这个 profile 是**聊天**用的，不是写代码。

### 关对了的

```
tool-pwsh / tool-fs / tool-fs-search
    ⚠️ 这是最关键的一条。她要是能读写文件，
    就能读 ~/.dsh-qqbot/** 里的全部会话、凭证、配置。
    一个在 QQ 上被陌生人搭话的角色，不该有这种能力。

tool-plugin-manager / tool-plugin-market
    她能自己装插件 = 能自己改行为边界

tool-goal / planning / plan-mode
    那是写代码的流程，聊天用不上

tool-skill
    读文件的能力，同上
```

### 关掉了但可能可惜的

```
tool-schedule      定时提醒自己
    她已经有 autonomy 的定时循环（bridge 侧），工具层的重复

tool-todo          待办清单
    聊天场景确实用不上

tool-ask-user      问她问题
    QQ 里问主人和直接用文字问没区别

present            文件卡片
    QQ 发不了文件卡片
```

### 真正少了的：`tool-jobs`（后台任务）

**如果她以后要跑长时间任务（比如转写），现在只能同步等。**
`bili_transcribe` 已经用 job_id 两步走绕过了，但那是那个插件自己实现的。

---

## 结论

**38 个工具不算少，反而偏多。**

关键是 `bili-scroll` 那 14 个里有一半她基本不碰：

```
bili_setup         装环境       —— 一次性
bili_login_start   扫码登录     —— 一次性
bili_login_poll    查扫码结果   —— 一次性
bili_config        改设置       —— 不该让她改
bili_whoami        查登录身份   —— 排查用
bili_status        看今天跑了没 —— 排查用
```

**这 6 个是运维工具，不是聊天工具**，占约 1,200 字定义。

**真正该问的是：要不要把这 6 个从她的工具集里摘掉。**
摘掉省 1,200 字，也少 6 个可能被误用的口子。

---

## 如果要加，加什么

**按「聊天陪伴」这个定位，缺的不是工具，是：**

```
一、没有 file 能力 → 她发不了图片以外的文件
    但现在 QQ 本来就不发文件，不需要

二、没有 jobs → 长任务只能同步等
    已经有 job_id 两步走的先例，够用

三、没有 present → 面板卡片发不到 QQ
    不需要
```

**所以我的判断是：不加，考虑减。**
