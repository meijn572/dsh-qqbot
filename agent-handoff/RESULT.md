# RESULT

Task ID: RETRIEVAL-030  
Status: READY FOR REVIEW  
实现分支 `refactor-020-retrieval-bounds-bge`  
基线 `refactor-019-retrieval-delivery@48eebdee599106f1a1cee82dc8e966d2c13a82f7`  
最终提交 [6d14745bc795bc6aa913400e9f521b6105072a9d](https://github.com/meijn572/dsh-qqbot/commit/6d14745bc795bc6aa913400e9f521b6105072a9d)  
[实现报告、参数及复验](https://github.com/meijn572/dsh-qqbot/blob/6d14745bc795bc6aa913400e9f521b6105072a9d/companion/RETRIEVAL-IMPLEMENTATION.md)

- 028 冻结 60 题 B100 唯一原话条数 P50/P95/最大为 23/43/65，增量 Token 为 1043/2457/4286。9 题超过 32 条，1 题超过 4096 Token。保留默认 32 条、4096 估计 Token。按 Event-first 去重取 K 后再算 B25，硬上限同样约束 B100。零值关闭新增原话，不裁节点和路径。
- 显式配置 COMPANION_BGE_DIR 后后台预热。部分就绪向量与全量 BM25 并用，故障降级。版本切换隔离旧任务，进程重启重新预热。未配置时默认关闭。
- 隔离环境真实启用已有 BGE-small-zh-v1.5，20 个 512 维向量与 3 个合成查询双榜首项检查通过。检索 18/18、Core 44/44、DSH Web/Desktop 基线 8 组、Review、Pin、冷恢复和故障回归 7 组通过。
- K 外材料不会因重复查询自动翻页，首条过长仍可能无原话交付。实际供应方计量、大库启动与 CPU 竞争、真实回答质量未验证。未下载模型、未调用在线主模型、未改正式数据、未合并或部署。
- 已核对 GitHub 实现文件，停止等待评审。
