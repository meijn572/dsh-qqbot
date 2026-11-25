# 标记清单：加一个新标记要改哪些地方

> 版本：2026-11-26
> 起因：加 `[[wake:]]` 时漏了三处，逐条记下来

现在有四种标记：`[[meme:]]` `[[mood:]]` `[[wake:]]` `[[state:]]`。

**每加一种，下面七处都要过一遍。少一处就是静默失效 —— 不报错，
只是那个地方不认它。**

## 一、协议（`plugins/dsh-remembers/app.mjs`）

```text
1  标记清单         「有四种标记，都写在正文后面」那一段
2  示例             「输出长这样」那两个代码块，
                    以及「每轮至少要有 mood、wake、state 三行」这句
3  单独一节          ## [[wake:...]] 讲清什么时候用、怎么写
```

**这三处容易漏的是 1 和 2。** 加了新一节但没改清单和示例，
模型会自己猜它放哪儿 —— 2026-11-26 它就猜错了 mood 的写法，
写成 `[[mood:xxx]]|yyy]]`（把两种形状拼了起来）。

## 二、插件的解析和剥离

```text
4  parseSelfReport  function 里加一条正则抽出来
5  stripSelfReport  那个 `\[\[(?:mood|state|meme):` 的正则加进去
```

`stripSelfReport` 不剥 `meme` 是有意的 —— 表情包要在发送时解析。

## 三、上传给服务端的 payload

```text
6  app.mjs 的 recordTurn payload  加字段（比如 wake_text）
7  client.mjs 的 hookTurnEnd      解构和请求体两个列表都要加
```

**第 7 处最容易漏。** `hookTurnEnd` 是逐字段解构再逐字段发，
不在那两个列表里的字段，请求发出前就被丢了。`state_text` 当年踩过
（注释就写在那里），`wake_text` 又踩了一次。

## 四、bridge 的剥标记

```text
8  bridge.py 加 XXX_RE          和 MOOD_RE / STATE_RE 同一套写法
9  strip_self_report 里剥       写 L0 / 交接待文本走这条
10 发送前那段也剥               clean_bubble_text 之后那几个 .sub()
```

**为什么插件剥过了 bridge 还要剥：** 两条不同的路。插件管写 L0，
bridge 管"这句话最终怎么发出去"，中间还会加工（清前缀、切气泡）。
各剥各的，所以两边都要加。

## 五、服务端

```text
11  如果这个标记要落库，加对应的解析和字段
    （wake 加了 state.wake / wake_ts 两列 + 迁移）
12  如果要显示在面板，加 /state 的返回字段和前端渲染
```

## 六、验证

**每一项都要造出真实输出看一遍，不能只看代码。**

```text
协议    新会话的 system prompt 里有这一节，且清单/示例都提到它
解析    parseSelfReport 能抽出来，stripSelfReport 能剥掉
payload 服务端真的收到了（打日志或查库）
bridge  strip_self_report 和发送前那条路都剥干净
显示    面板上能看到
```

**只验「代码改了」不算验过。** 这次状态页空白就是因为替换脚本报成功、
实际没写进去 —— 而它只检查了「匹配到旧文本」，没检查「新文本在」。

## 七、这次的三个漏

```text
漏 1  协议清单还写着「有三种标记」        → 她不知道 wake 该放哪
漏 2  示例只有 mood + state              → 她猜错了 mood 的竖线写法
漏 3  bridge 没剥 wake                   → [[wake:平常]] 原样发到 QQ
```

三条都不是报错，都是"看起来正常、其实少了一样"。
