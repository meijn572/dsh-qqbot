# RESULT

Task ID: RETRIEVAL-027  
Status: READY FOR REVIEW · OFFLINE ONLY

[refactor-017-idf-query-information](https://github.com/meijn572/dsh-qqbot/tree/refactor-017-idf-query-information) · 实验提交 `9c40e642e56810dd7eb3fa23695cc8087faa17b2` · 报告提交 `9ee219d8df53a7dfc0bf0aac15b40c6ae495481b` · [脱敏报告](https://github.com/meijn572/dsh-qqbot/blob/9ee219d8df53a7dfc0bf0aac15b40c6ae495481b/companion/experiments/retrieval_027/README.md)

**IDF 只能部分区分当前输入能否单独检索。没有发现超出长度基线的稳定收益，不建议用于控制当前输入与话题语境的优先级。**

计算前冻结 54 条输入、意图、主题与标签，含 024 的 16 条、025 的 8 条和 30 条合成压力样例。按主题族探索与留出各 27 条。0 依赖前文 14 条，1 部分线索 16 条，2 独立充分 24 条。单一 AI 审阅者，无独立复标。主窗口 Node 786 篇、Event 3,486 条，另以 63/550 的小窗口检验词典影响。

| ROC-AUC，充分 / 至少有线索 | Node | Event |
|---|---:|---:|
| 平均 IDF | .539/.773 | .443/.521 |
| 最高 IDF | .462/.501 | .544/.439 |
| 唯一 IDF 总和 | .602/.568 | .655/.521 |
| 相同有值样本直接数分词 | .638/.578 | .678/.581 |

- 主索引有 7/4 题无可用 IDF，均含明确输入。各词典过半词 df=1，P75/P90 已等于最大值。严格超过者恒为零，改计单文档词也不稳定。
- 无关签名、长承接和词面重复会抬高总和。明确的新事实可能分低，空泛附和也可达到峰值。缩写和空格导致有效词消失。Node 平均值只对部分任务有信号，留出仅两个有值的完全依赖语境样例。
- 离线示例中 Node 总和 ≥20 留出误高 2/2、误低 3/14，Event 总和 ≥30 留出误高 2/2、误低 5/14。不可校准，未实施任何阈值。

运行 `python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_027 -v`，8 项全过。完整计算复跑字节一致。代码、合成样例及脱敏报告已读回核对。未上传私有明细、调用模型、运行候选检索、改变生产或 main。本轮不判断实际命中和交付价值。已停止等待评审。
