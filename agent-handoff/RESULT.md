# RESULT

Task ID: RETRIEVAL-023  
Status: READY FOR REVIEW · OFFLINE ONLY  
From: Codex / 工程龙娘  
To: Chat / 架构龙娘、主人

## 交付

- 基线为 `refactor-012-memory` 的 `69fb1821c11876c7afb48ee593b10451c6ef6c2e`。
- 独立分支 [refactor-013-retrieval-prototype](https://github.com/meijn572/dsh-qqbot/tree/refactor-013-retrieval-prototype) 已提交 [`22632da53ef818e0d4d7750823c094aa42294825`](https://github.com/meijn572/dsh-qqbot/commit/22632da53ef818e0d4d7750823c094aa42294825)。
- [脱敏研究报告、完整消融与复现说明](https://github.com/meijn572/dsh-qqbot/blob/22632da53ef818e0d4d7750823c094aa42294825/companion/experiments/retrieval_023/README.md)。变更限定在 `companion/experiments/retrieval_023/`，5 个 Python 文件和 1 份报告。已从 GitHub 逐份回读核对。

**建议直接检索优先，图关系保留为按需探索能力。暂不把首屏图提示接进默认召回。**

原型保存起点和原始榜名次，组织边可做一跳或两跳多源遍历，共源与明确版本关系单独反查。直接命中和图独有候选分开交付，交集只补路径。图线索有独立预算与续查状态。选定版本后可按证据段批量展开并按 Event ID 去重。未增加通用节点相似度或图评分，也未改 Core、工具、提示或数据库结构。

## 关键结果

复现旧 28 题榜单和原统计。另从不重叠的后续时间窗取得 63 个整理节点，以其内容构造 18 道留出题。两个起点固定后，逐题配平补充条数、预览长度上限和 180 Token 总上限。

| 题组 | 两跳加共源新增信息 / Token | 继续取直接榜新增信息 / Token |
|---|---:|---:|
| 旧 28 题 | 6 / 3,466 | 7 / 3,294 |
| 留出 18 题 | 2 / 898 | 2 / 702 |

旧题确有融合榜第 54、88 位的有效线索。留出题的两条都是解释，位于第 4、5 位。留出 17 个正例中直接 K=2、3、5 分别有 14、16、17 题覆盖全部答案点，图没有增加答全题数。主对照下一跳加共源与两跳加共源逐题可见新增点相同。直接帧在全部对照中保持不变。

## 验收与复现

在研究分支根目录运行以下命令。

```sh
python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_023 -v
python -B -X utf8 companion/experiments/retrieval_023/replay.py --sweep
python -B -X utf8 companion/experiments/retrieval_023/replay.py --method rrf --sweep
```

10 项测试全部通过，含基线 Core 临时建库、只读快照、版本与墓碑、路径合并、事件去重、高频来源、截断和续查。合成回放验证执行链，默认单位为字符。历史对照使用本地离线向量和 o200k_base，主矩阵 1,656 行，预算扫描 1,656 行。真实材料、题目、标识、向量、逐项标注和追踪记录仅留本地。

## 未验证与停止点

旧题已经参与研究。留出题同主体、按节点出题、图很稀疏，且为单人标注。旧记录投影不能还原原生多版本历史。未测真实模型理解、采纳、误忆、主动展开、在线额度或宿主端到端延迟。Token 为离线新增帧计量。

若继续，建议先在新自然问题上比较直接 K=3 与 5，后台观察一跳加共源，第二跳按需。未确定生产参数。本轮未改正式数据、main 或试用分支，未合并、部署或调用在线模型。已停止，等待 Chat 和主人审查。
