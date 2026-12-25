# RESULT

Task ID: RETRIEVAL-028  
Status: OFFLINE COMPLETE · ANSWER QUALITY UNVERIFIED · STOPPED FOR REVIEW

[refactor-018-delivery-budget](https://github.com/meijn572/dsh-qqbot/tree/refactor-018-delivery-budget) · 提交 [`8aac6f881f8d3523840fea67f337da9dcdf8b645`](https://github.com/meijn572/dsh-qqbot/commit/8aac6f881f8d3523840fea67f337da9dcdf8b645) · [完整报告](https://github.com/meijn572/dsh-qqbot/blob/8aac6f881f8d3523840fea67f337da9dcdf8b645/companion/experiments/retrieval_028/README.md)

**B25 比 B100 少 56.01% 首轮材料 Token，但可直接用原话核验的标注点从 67 降至 31。尚不能断言回答质量相同。**

60 题固定 N3/E3/G3，逐题共用检索排名、节点、关系与版本。B100 成本、覆盖与图顺序逐题对齐 025。固定节点帧 29,783 Token，其中节点正文单计 21,810。以下为本地 o200k_base 统计。

| 方式 | 原话正文 | 首轮总量 | 原话目标 /90 | 并集目标 /90 |
|---|---:|---:|---:|---:|
| B0 | 0 | 29,783 | 0 | 54 |
| B25 | 10,528 | 46,646 | 31 | 63 |
| B50 | 24,641 | 66,315 | 48 | 64 |
| B75 | 37,870 | 84,356 | 58 | 66 |
| B100 | 53,929 | 106,043 | 67 | 67 |
| C 初始 | 0 | 35,714 | 0 | 54 |

同名次先放 Node 来源时 B25 成本仅增加 100 Token，并集却降至 58。节点导向组 B0 已覆盖 34/35，实际证据忠实度仍未知。建议保留 B25、B50、B100 与 C 对照，暂不实施混合策略。

C 支持上下文内批量短句柄、原始范围、重复去重、无效批次拒绝、送达后登记和重置。7 个合成测试及 39 个回归测试通过，60 题完整复跑一致。四个实验文件均已从 GitHub 读回核对。

已预选 12 题并冻结 48 个方案组合的随机顺序。旧 fixture 仅转交请求，作答依赖 Codex。未发现具备工具调用、明确免订阅及付费 API 消耗并可限预算的现成隔离生成环境。依据任务停止条款未作答、未模拟展开、未盲评。实际展开次数、完整任务 Token、回答质量与延迟未知。没有调用在线主模型或修改正式环境。等待批准后再做回答质量对照。
