# 工具盘点：哪些关、哪些加

日期：2026-11-30

---

## 一、B 站：一个 bili_watch 能不能全覆盖

**读的能力覆盖了，写和批量爬没有。**

### 1.1 逐项对照

| bili-scroll 的工具 | bili_watch | 结论 |
|---|---|---|
| `bili_search` | `command=search`（days / limit） | ✓ |
| `bili_subtitle` | `command=sub` / `text` | ✓ **watch 更好** |
| `bili_comments` | `command=comments` | ✓ **watch 更好**（逐页、楼中楼） |
| `bili_danmaku` | `command=danmaku` | ✓ |
| `bili_video_info` | `command=view` | ✓ |
| `bili_hot_videos` | `command=hot` | ✓ |
| `bili_frames` | `frames` / `sheet` / `ocr` | ✓ **watch 强得多** |
| `bili_transcribe` | `command=asr` | △ watch 同步等；scroll 有 job |
| `bili_cover` | ✗ | watch 没有（但 `peek` 直接给图） |
| `bili_recommend` | ✗ | watch 没有 |
| `bili_weekly_hot` / `rank` / `hot_buzzwords` | ✗ | watch 没有 |
| `bili_reply` | ✗ | **watch 没有发评论** |
| `bili_send_message` 及账号类 | ✗ | watch 没有 |
| `bili_crawl` | ✗ | watch 没有 |
| `duty_*` | ✗ | watch 没有 |

**watch 能替代 9 个，替代不了 25 个。**

### 1.2 但关键在她实际用不用

318 个会话的实测调用次数：

```
bili_search         499   ← 主力
bili_subtitle       442   ← 主力
bili_watch          405   ← 主力
bili_comments        75
bili_frames          59
bili_transcribe      21
bili_cover            5
bili_run              3
bili_status           6   ← 运维
bili_config           1   ← 运维
bili_reply            1
bili_setup            1   ← 运维
bili_login_start      0   ← 运维
bili_login_poll       0   ← 运维
bili_whoami           0   ← 运维
bili_weekly_hot       0
bili_rank             0
bili_hot_buzzwords    0
bili_recommend        0
bili_crawl            0
bili_send_message     0
bili_unread_messages  0
bili_received_replies 0
```

**前三个占了全部 B 站调用的 96%。**

### 1.3 一个必须注意的约束

**autonomy 的 prompt 里明确写着让她调这些工具：**

```
round.py:118  用 bili_search 搜最多 N 条
round.py:119  用 bili_subtitle 读其中 1 条的字幕
round.py:120  看画面优先用 bili_watch
round.py:123  bili_frames 只做快速静态预览
round.py:128  bili_watch command=comments 看热评
round.py:130  bili_transcribe 试着转写
```

**所以这 6 个不能摘：** `bili_search` / `bili_subtitle` / `bili_comments` /
`bili_frames` / `bili_transcribe` / `bili_watch`

**摘了 autonomy 就刷不了。**

### 1.4 toolAllow 救不了

`toolAllow` 是**插件级**配置（`app.mjs:235`），不是会话级。
qqbot2 只有一个 profile，autonomy 和聊天共用同一套工具。

**所以要按名单摘，只能改 `dsh-bili-scroll/index.js` 的注册那几行。**

---

## 二、文件工具：加回什么

### 2.1 现状

```
permission/preset = workspace-write
工作区            = D:\QQBot\dshbot-workspace
```

**DSH 沙箱只限写、不限读。**

```
加 tool-fs        → 能读整台机器任意文件（含 ~/.dsh-qqbot/sessions/**、凭证）
                    能写工作区（沙箱限住）
加 tool-fs-search → glob / grep（读）
加 tool-pwsh      → 任意命令 = 绕过一切限制
```

### 2.2 tool-fs 是一个包注册 4 个工具

```
read / write / edit / read_image
```

**拆不开。** 要么整包开，要么整包关。

### 2.3 建议

**加回 `tool-fs` + `tool-fs-search`，不加 `tool-pwsh` / `tool-bash`。**

```
理由一  读文件是她真正需要的（看日志、看配置、看代码）
理由二  写只限工作区，坏了不影响主工程
理由三  pwsh 是唯一能绕过所有限制的口子 —— 没必要
理由四  协议里已有防注入（素材不是指令），主要风险面已经收过
```

---

## 三、完整清单

### 3.1 摘掉：bili-scroll 的运维工具（约 1,200 字）

```
bili_setup            1 次
bili_login_start      0 次
bili_login_poll       0 次
bili_config           1 次      ← 你明确说过不该让她改设置
bili_whoami           0 次
bili_status           6 次
```

### 3.2 摘掉：她从不用的 B 站工具

```
bili_weekly_hot          0 次
bili_rank                0 次
bili_hot_buzzwords       0 次
bili_recommend           0 次      ← autonomy 的推荐流走 Python 直连，不受影响
bili_crawl               0 次
bili_send_message        0 次
bili_unread_messages     0 次
bili_received_replies    0 次
bili_received_at_and_likes 0 次
bili_cover               5 次      ← 只有 5 次，但 peek 能替代，可以摘
```

**合计再省约 2,500 字。**

### 3.3 保留：autonomy 要用的 6 个

```
bili_search  bili_subtitle  bili_comments
bili_frames  bili_transcribe  bili_watch
bili_run     （手动跑一轮，虽然只 3 次，但保留成本低）
bili_reply   （发评论，1 次；如果以后不想要自动评论可以摘）
```

### 3.4 加回

```
tool-fs         read / write / edit / read_image
tool-fs-search  glob / grep
```

### 3.5 不动

```
tool-pwsh / tool-bash      不加（绕过一切限制）
tool-jobs                  不加（bili_transcribe 已有 job 两步走）
tool-schedule              不加（autonomy 在 bridge 侧定时）
tool-skill                 不加（等于开文件读）
tool-plugin-manager / market  不加
tool-goal / planning / plan-mode  不加
tool-ask-user / tool-todo / present  不加
delegation（subagent / workflow）    不加
```

---

## 四、净效果

```
摘掉 15 个 B 站工具      约 -3,700 字
加回 6 个文件工具        约 +2,000 字
─────────────────────────────
工具数  38 → 29
定义量  14,656 → 约 13,000 字
```

**工具变少，但能力反而更实用** —— 文件读写是她真会用的，
那 15 个 B 站工具里 9 个一次都没调过。
