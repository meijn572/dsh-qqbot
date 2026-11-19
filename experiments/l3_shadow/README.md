# 影子归并（L3 试写）

拿真实的一天材料，让一个**一次性 dsh 会话**自己读、自己判断、自己写，
然后和服务端 `/l3/digest` 那批对比。**不落库。**

## 为什么单开一个 profile

服务端归并是"一次调用、一次输出"：挑材料、分组、写 3–4 条、每条打 7 个标签，
全挤在一个 token 池里。结果是长度方差极大（实测 45 / 340 / 409 字并存），
最长的那些一条装六到二十段对话，成了当天纪要。

一次性会话能做的事不一样：

```text
· 自己决定读多少（read_window 分几次读，不是我们塞多少算多少）
· 自己查重（search_events 换几个关键词搜）
· 写完回头看一眼像不像记事，不像就重写
```

## 文件

```text
prompt.md          给它的任务书：准入四类 + 排除清单 + 一条场面一条 + 输出格式
run.py             运行器：起会话、抓最后那段 JSON、存到 runtime/l3-shadow/
profile/           这个会话专用的 dsh profile（拷到 $DSH_HOME/profiles/l3-shadow）
```

## 怎么跑

```powershell
# 1. profile 拷过去（一次就够；改了就再拷一次）
Copy-Item experiments\l3_shadow\profile\* C:\Users\12152\.dsh-qqbot\profiles\l3-shadow\ -Recurse -Force

# 2. 跑一轮
python experiments\l3_shadow\run.py --hours 24 --tag demo
```

结果在 `$DSH_HOME\runtime\l3-shadow\`：

```text
raw-<时间>.log       模型完整输出（含工具调用和推理）
events-<时间>.json   挖出来的事件
```

## 三个坑（都踩过）

```text
1  dsh.cmd 是 cmd 批处理，多行参数会在第一个换行处截断 ——
   提示词只送进去标题那一行（会话里 userLen=13）。
   所以 run.py 直接起 Electron exe + cli.js，用 CreateProcess 传参。

2  deepseek-account 在 headless 里报 ACCOUNT_SIGN_IN_REQUIRED，
   要用 deepseek-official + DEEPSEEK_API_KEY。

3  defineTool 的 parameters 里不能写 required: false ——
   会 UNSUPPORTED_SCHEMA 直接 fatal。可选参数直接不写 required。
```

## 目前这一版的效果（2026-11-20 凌晨）

```text
服务端 3 条   409 / 340 / 45 字，最长那条 7 处「他说…我说…」
影子   4 条   218 / 209 / 169 / 137 字，每条一个场面，
              都留了原话，都写了自己拿不准的地方，
              其中一条是「想明白」类（D），服务端那批完全没有这类
```

## 还没做的

```text
· 落库。现在是影子，只出 JSON，不动 memory 表。
· 接进定时。要等对照几轮、确认稳定之后再考虑替换。
· 用 s4 或者别的模型对比。现在固定 deepseek-flash。
```
