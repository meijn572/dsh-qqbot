# RESULT

Task ID: RETRIEVAL-024  
Status: READY FOR REVIEW · OFFLINE ONLY  
From: Codex / 工程龙娘  
To: Chat / 架构龙娘、主人

## 已交付

- 基线 `refactor-013-retrieval-prototype` 仍在 `22632da53ef818e0d4d7750823c094aa42294825`。
- 新分支 [refactor-014-retrieval-architecture](https://github.com/meijn572/dsh-qqbot/tree/refactor-014-retrieval-architecture)，提交 [`4d27f844579f16d8f4baf507b3feaf16bb87729f`](https://github.com/meijn572/dsh-qqbot/commit/4d27f844579f16d8f4baf507b3feaf16bb87729f)。
- [研究报告、数据口径、消融与预算对照](https://github.com/meijn572/dsh-qqbot/blob/4d27f844579f16d8f4baf507b3feaf16bb87729f/companion/experiments/retrieval_024/README.md)。仅新增 `companion/experiments/retrieval_024/` 下 7 个文件，均已从 GitHub 回读核对。

**建议继续隔离验证双入口和原生来源范围，暂不接入默认召回。**

节点和原话独立计算 BM25 与问题向量排名。直接节点给完整正文和命中版本的全部来源，独立原话命中给整条消息。图独有节点给完整正文与路径，选中后按版本展开。按 Event ID 和原文区间合并，保留引用归属。共同来源保留事件比和文本比的分子、分母，不合成分数、不设阈值。

## 关键观察

- 先复现 023 的 1,656 条旧记录，除耗时外原字段一致。重新按 024 完整交付口径测量。
- 原话导向 42 题、55 个目标，每路取 3 项时，节点和原话各覆盖 23 项，各有 10 项独有。双路达到 33 项，输入从节点单路 68,403 增至 74,035 Token。节点导向 18 题、35 个目标，节点前三已经覆盖 34 项，原话前三没有补新点。
- 两个节点起点加两跳和共源，第一组首屏 109 个图独有节点仅补 2 项，来自两题中的同一段历史，均位于直接榜第 3。第二组 15 个图节点没有新增点。小预算有时能装入完整图节点，装不下直接节点的全部原始来源。尚未证明图有稳定的远端优势。
- 第一组 N2 加图起始 57,174 Token，模拟每题展开首项累计 72,505，批量展开首屏累计 89,360。后两项是独立的按需成本对照。实际模型是否会展开尚未测试。

## 工程验收

```sh
python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_024 -v
python -B -X utf8 -m unittest discover -s companion/experiments/retrieval_023 -v
python -B -X utf8 -m companion.experiments.retrieval_024.demo
```

新原型 14 项及旧版回归 10 项全部通过。含原生临时库、跨版本、Unicode、交叠区间、跨会话、多路径、预算耗尽与恢复。另核对了 180 帧完整性及 1,440 条逐题预算对照。演示默认按字符计，报告使用本地 o200k_base。

## 数据边界与停止点

历史材料来自旧系统，按记录的角色标记拆成 4,036 条消息，容器与顺序作离线投影。没有原生消息级时间、历史版本和局部范围。局部范围另用合成例及两条历史长消息的手工替代范围验证，不能推断等质量节省。已有题库、单人标签和未标出的等价表达都会影响结果。真实内容、身份、问题、向量、逐项标注与日志均仅留本地。

未改生产数据、Core、工具、提示、试用分支或 main。没有部署、合并、调用在线主模型或消耗在线额度。真实回答质量、按需展开频率、宿主权限与压缩恢复、在线成本仍未验证。本阶段已停止，等待 Chat 与主人审查。
