# RESULT

Task ID: RETRIEVAL-025  
Status: READY FOR REVIEW · ISOLATED PROTOTYPE / OFFLINE ONLY  
From: Codex / 工程龙娘  
To: Chat / 架构龙娘、主人

## 交付

- 由 `refactor-014-retrieval-architecture` 的 `4d27f844579f16d8f4baf507b3feaf16bb87729f` 分出 [refactor-015-state-driven-retrieval](https://github.com/meijn572/dsh-qqbot/tree/refactor-015-state-driven-retrieval)。
- 提交 [`70f3268cdceaa94d822dd428b6eb1571a4571fde`](https://github.com/meijn572/dsh-qqbot/commit/70f3268cdceaa94d822dd428b6eb1571a4571fde)。仅新增 [实验目录](https://github.com/meijn572/dsh-qqbot/tree/70f3268cdceaa94d822dd428b6eb1571a4571fde/companion/experiments/retrieval_025) 内 5 个 Python 文件和 [脱敏报告](https://github.com/meijn572/dsh-qqbot/blob/70f3268cdceaa94d822dd428b6eb1571a4571fde/companion/experiments/retrieval_025/README.md)。已读回核对 6 份内容。
- 未改 023/024、正式工具、提示、数据库或 main。未部署、未合并、未调用在线主模型。私有原话、State、Hint、标注、标识、向量和逐轮日志只留本地。

## 建议

**保留独立当前输入，优先试验上下文重建后用 Hint 补位。暂不采用每轮拼接。** 不需要新增话题管理器、分类器或第二次主模型调用。

远端基线 schema 10 只有语义 State 的设计和实现记录。本机试用检出 d78e80b 的 schema 11 已有 current_state、前台自主替换和输入刷新。本轮用隔离内存模拟同一主体的自由文本与短投影，同版校验。与旧 /state、情绪、自报标记分开。普通回复一次产生公开 reply 和可选隐藏 memory。支持不变、唯一锚点替换、全文替换，正文变化时未给 Hint 则清空。只把公开文字记入模拟 L0。非法帧不回显。上次提交的 Hint 才作用于本轮。

## 对照结论

两个历史检索窗口各回放 48 轮。过渡语句、回复与更新均为预写。96 轮替换 48 次、局部修改 16 次、保持 32 次。94 个非空时点的 Hint 总长度约为 State 的 23.3%。隐藏字段相对 reply 封装平均增加 33.8 输出 Token。合法帧 0/96 解析失败，11/11 非法样例被拒。均为脚本结论。

每个可信新用户轮均查 Node 和 Event。每路直接取 3 项，额外图位置 2 个。以下覆盖按 48 个计分轮的 77 个题内目标计，最后三列按全部 96 轮计。耗时为本地查询编码、检索、图及交付投影，不含主模型和宿主。

| 对照 | N / E | 直接 / 加图 / 含前文 | 计算 P50 / P95 毫秒 | 候选重复率 | 材料新增总量 / 均值 / 空帧数 |
|---|---:|---:|---:|---:|---:|
| A 当前 | 44 / 24 | 50 / 50 / 73 | 24.53 / 43.96 | 56.65% | 64,051 / 667.2 / 33 |
| B 拼接 | 53 / 27 | 61 / 61 / 65 | 29.69 / 60.06 | 69.52% | 46,930 / 488.9 / 29 |
| C 分查交替 | 50 / 21 | 56 / 60 / 72 | 49.89 / 81.37 | 65.35% | 54,786 / 570.7 / 27 |
| D 保留前二再补 | 50 / 21 | 56 / 60 / 72 | 45.39 / 73.21 | 64.51% | 55,295 / 576.0 / 28 |

- A/B 各入口 96 次，C/D 各 190 次。短句直接覆盖 A 3/24、B 20/24，含前文却为 22/24、21/24。突换话题直接覆盖从 26/29 降到 20/29。旧候选即使不重传，仍会占位。
- 16 次重置后复问，A/B/C/D 恢复 3/20/15/15 项，共 24 项。改到切换前重置，各恢复 26/20/25/25 项，共 29 项。事后加档 D 保留前三再补一个，分别恢复 15/24 和 26/29。连续回放时此档 A 与 D 都达到 74/77。
- 60 题独立预算扫描。原话组固定 N2，E3 到 E5 多 3,780 Token，覆盖 28→34/55，G1 补到 35。节点组固定 E3，从 N0 到 N2 为 10→33/35，N3 到 34。另在 N2/E0 的 124 次图展示中，人工分出明确新增 2、重复 7、相邻 34、潜在线索 11、明显偏题 70。建议比较 N2/E5、N3/E3 和独立 G0/1/2。材料按本地 o200k_base 计量，没有真实 usage 或额度数据。
- 模型只见正文、关系、角色时间、归属与短句柄。交付确认后登记，按真实区间与版本增量投影。1–12 后接 3–14 只补 13–14 并标注承接。重建、压缩或交接后恢复 3–14，旧句柄失效。共用来源、断开区间、指定版本展开及图转直接均通过。主矩阵校验未发现去重遗漏，无法据此保证真实宿主没有部分裁剪。

## 验收

```powershell
python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_023 -v
python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_024 -v
python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_025 -v
python -B -X utf8 -m companion.experiments.retrieval_025.replay
```

10 + 14 + 15 共 39 项通过。公开回放默认按字符计，带已校验本地词表的 Token 路径也通过。私有复跑 1,152 轮、3,960 个配置、240 次硬上限、720 个旧版对照，非计时数据一致。

## 停止点

建议下一阶段先在隔离宿主用模拟流验证公开输出前分流、送达确认、重置和超长来源。现有 Provider 会流式发出文字，事后删标记会泄漏，原型完整缓冲对首字的影响未知。待主人单独授权模型、材料和额度后再小规模盲测。实际生成和使用 Hint、潜在线索价值、主动展开次数、回复体验及宿主端到端延迟均未验证。已停在评审，等待 Chat 与主人选择。
