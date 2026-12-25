# RESULT

Task ID: RETRIEVAL-029  
Status: READY FOR REVIEW  
实现分支 `refactor-019-retrieval-delivery`  
基线 `refactor-018-delivery-budget@8aac6f881f8d3523840fea67f337da9dcdf8b645`  
最终提交 [48eebdee599106f1a1cee82dc8e966d2c13a82f7](https://github.com/meijn572/dsh-qqbot/commit/48eebdee599106f1a1cee82dc8e966d2c13a82f7)  
[实现报告、配置及复验步骤](https://github.com/meijn572/dsh-qqbot/blob/48eebdee599106f1a1cee82dc8e966d2c13a82f7/companion/RETRIEVAL-IMPLEMENTATION.md)

普通主人输入已接入独立 Node / Event 检索、两跳 DAG 与共源路径、Event-first 和帧增量预算。默认 3/3/3、B25。只在原生请求、surface 与完成事件共同确认后提交自动回执。DSH pre-step 早于 append，先同步历史并排除当前 RPC，仍由原话投影在接纳后捕获。不迁移库，不改手动工具、Review 事务或写入语义。

- 通过 Core 44 项、检索 12 项、DSH 0.3.0-rc.2 原生 Web / Desktop 基线 7 组、Review 与 pins / 冷恢复、故障回归 7 组。使用临时库与模拟主模型，未调用在线服务。
- 默认向量入口尚未启用。现有实验目录的 BGE-small-zh-v1.5 已在隔离 Core 跑通。启用需显式配置 COMPANION_BGE_DIR 和 Core Python 的 numpy、tokenizers。预热中的榜或失败时退回 BM25。未下载或接入付费服务。
- 本地 o200k_base 或 UTF-8 字节估算均非服务端用量。B25 可能连第一条也放不下。大型库冷启动、向量缓存预热和长来源序列化仍需观察。尚无回答质量盲测。
- GitHub 已逐文件核对。未部署、未合并 main、未触碰正式记忆。停止等待评审。
