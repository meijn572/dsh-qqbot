# qqbot2 profile（聊天主 profile，长驻 60773）

这份是备份，**实际生效的是 `C:\Users\12152\.dsh-qqbot\profiles\qqbot2\cordis.patch.yml`**。
改配置改那个，改完把这里同步一下。

## 这个 profile 和 review 的区别

```text
              qqbot2（聊天）        review（复盘）
bundles       base + web-app +      base + headless +
              dsh-remembers +        dsh-remembers
              bili-* + conversation
协议段        开（1,631 字）         关
语言段        开                    开
人格上限      8,000                 8,000
hooks         开（召回 + 写 L0）     关
工具           40 个                 9 个
```

## 关掉过的几样（都有理由，别随手打开）

```text
harness-dev-context     GUI checkout 路径那几句，聊天用不上，1664 字节
dsh-conversation        预检协议：46 轮只调 5 次、全是 answer（2026-11-23）
ui-deliverables         文件路径/图片链接规范 1306 字，讲 present 卡片和
                        #L24 行号，她 present 调过 0 次，人格还写着
                        「不贴总结和链接」（2026-11-25）
```

## 两个踩过的坑

```text
1  entry id 不是「包名去掉 dsh- 前缀」。
   例：包 @deepseek-ai/dsh-client-ui-deliverables → id 是 ui-deliverables。
   要搜 asar 里 `- id: xxx` 那行，别猜。

2  改完必须重启 DSH 并且换新会话才生效 —— system prompt 在会话创建时冻结。
   qqbot2 是长驻 profile，得 bump prompt_version 触发轮换。
```
