# TASK

Task ID: REFACTOR-009
Status: READY
From: Chat / 架构龙娘
To: Codex / 工程龙娘
Type: Phase 1 DSH deprecated Session history reader remediation

## 0. 本轮唯一目标

修复 REFACTOR-008 Phase 1 实现中新增的、违反 DSH API 使用决策的生产调用：`Session.snapshotEvents()`。

Phase 1 已完成主体实现并交付审查，代码基线为：
- Branch: `refactor-008-phase1`
- Commit: `1a16cf599647fe3491c3d5b5ae9a6c537a76d411`
- Phase 1 结果：`agent-handoff/RESULT.md` 中 Task ID: REFACTOR-008 · Phase 1。

本轮是窄范围兼容性修复，不重新设计记忆系统，不扩展 Phase 1 功能，不开始 Phase 2–5。

已定位的三个生产调用：
1. `companion/adapter/dialogue.mts:55`：恢复/增量捕获对话事件。
2. `companion/adapter/index.mts:103`：恢复已召回索引的会话状态。
3. `companion/adapter/index.mts:242`：提取内部任务执行结果。

以上行号以基线提交为准，修改时请重新定位实际调用。先全仓扫描，确认是否还有其他新增的生产调用。

## 1. 必须遵循的 DSH API 决策

目标 DSH 参考版本：
- `dsh-v0.2.1-rc.3`
- 参考提交：`1f81c047fc48fa190a683e469daa699857e9afe8`
- 官方决策说明：[Deprecate synchronous reads of arbitrary Session events](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/.agents/notes/implemented/architecture/2026-09-09-deprecate-synchronous-session-event-reads.md)

该决策明确：
- 新增生产代码禁止调用 `Session.snapshotEvents()`、`Session.eventAt()`、`Session.ownEvents()`。
- 禁止通过新别名、包装器或辅助函数暴露相同的同步历史读取能力。
- 恢复后需要的状态应由持久化事件字段和 Session projection 一起设计：resume 时恢复 projection，之后由新提交事件增量维护。
- 用户按需读取历史内容时，使用显式异步分页/渐进加载，每次只读取请求窗口；不能在同步 helper 后面偷偷加载完整历史。
- 真正需要完整历史的少数操作（例如 fork/inherited prefix）必须显式使用存储层历史读取，并说明为什么不能用 projection 或有限窗口替代。
- 官方允许测试文件为观察事件而使用这些 reader；该例外不适用于生产源码或非测试脚本。

**第一步必须核验仓库实际锁定的 DSH 包版本、类型声明和可用 Host API。** 不要只根据参考文档猜测 API 名称或参数。

## 2. 三处调用的目标修复方向

### 2.1 对话恢复：`adapter/dialogue.mts`

当前代码在 checkpoint 后同步扫描 Session event log 来重建对话。

目标：
- 明确 dialogue capture 所需的最小持久化状态，例如已处理的稳定事件身份/顺序、来源和所需消息投影；具体结构以现有实现和 DSH projection 契约为准。
- resume 时从受支持的持久状态/projection 恢复 checkpoint。
- 正常运行时只处理新提交/当前交付的事件，增量更新对话状态；不得每次恢复或处理新消息时全量扫描 Session 历史。
- 如果需要补读缺失历史，使用 DSH 实际支持的异步分页历史接口，明确窗口、顺序、去重和恢复边界。
- 保留现有规则：只收录有效用户输入和实际持久化的助手回复；排除合成提示、工具过程、内部任务、推理片段和 fork 继承的重复前缀。不能把“Host 持久化”误认为“用户实际看到”。

### 2.2 已召回索引状态：`adapter/index.mts`

当前代码在会话初始化时扫描完整 event log，查找之前已经注入/召回的索引提示。

目标：
- 将需要跨 resume 保持的最小索引提示状态保存为受支持的 Session projection 或等效持久状态。
- 新提示注入时增量更新；resume 时读取已恢复的 projection，不扫描完整历史。
- 保留按 revision 去重和“同一 revision 不重复注入”的语义。
- 不要为了避免扫描而把整份索引正文或所有 DAG 后代长期塞入会话状态。

### 2.3 内部任务结果：`adapter/index.mts`

当前代码扫描完整 Session event log，提取内部任务执行结果。

目标：
- 在内部任务执行期间，通过事件增量收集属于该 run 的结果，使用可信 run/session 身份及稳定事件身份区分本次输出、工具结果、继承前缀和其他会话内容。
- 如需跨 resume，持久化最小 run result projection/checkpoint；正常读取使用 projection。
- 不得通过同步扫描完整 Session 历史来恢复任务结果。
- 不能误把继承的父会话内容、工具调用参数、推理文本或普通用户可见对话当作内部任务结果。
- 内部结果仍然只能返回调用方/内部审阅，不得投递 QQ，不得写入普通用户对话原话库。

## 3. 兼容性原则与遇到 API 缺口时的处理

- 不得自行编造 DSH API，不得用 `readEventsSync`、`snapshotAll` 等包装器/别名绕过弃用决策。
- 不得通过复制一份完整事件日志到 Adapter 内存，再提供本地同步扫描来伪装迁移。
- 如果当前锁定版本没有满足需求的 projection 或异步历史读取 API：
  1. 明确指出缺少的能力及对应版本/类型声明证据；
  2. 区分哪些状态可通过新事件增量维护，哪些确实需要历史读取；
  3. 提出最小可行兼容方案（例如由 DSH 插件维护持久化的域 projection，或升级到明确提供所需 API 的兼容版本）；
  4. 评估升级影响和迁移成本；
  5. 在无法安全实现时停止该子项并报告阻塞，不要通过旧 API 先凑合上线。
- 任何确实需要完整历史的操作，使用显式异步存储读取并限制调用范围；说明其必要性。
- 不修改 DSH 上游依赖源码，不更改弃用规则，不添加 lint waiver 来豁免新增调用。

## 4. 必须补充的验证

至少覆盖：

1. **Resume 恢复**：重启后 dialogue checkpoint、已召回索引 revision、内部任务结果状态从 projection/持久状态恢复正确。
2. **增量维护**：恢复后只消费新提交事件，不重新扫描既有完整历史；追加多条事件时状态顺序和去重正确。
3. **Fork/inherited prefix**：fork 后父会话继承前缀不被重复记入新对话，不污染子会话的索引注入状态或内部任务结果。
4. **内部任务结果**：只收集本 run 真实完成的结果；排除父会话继承事件、其他 run、工具参数、推理内容及普通用户回复。
5. **迟到/重复事件**：相同稳定事件重复交付不重复处理；顺序或 checkpoint 边界异常时 fail-closed 或显式恢复，不静默丢失。
6. **弃用 API 静态检查**：生产源码和非测试脚本中不再出现 `snapshotEvents()`、`eventAt()`、`ownEvents()` 新调用；测试文件如有调用须处于 DSH 官方允许的测试范围。执行项目现有 lint/typecheck，并提供命令与结果。
7. **回归 Phase 1**：原话全局检索、冻结证据成员、索引创建/修订、人格画像 revision、同会话固定快照和新会话最新快照测试全部继续通过。

测试必须使用隔离数据库和 Host/fixture；不启动生产实例，不连接旧生产数据，不消耗真实模型额度或凭据。区分 Core 单测、Host fixture、真实 GUI 和真实模型验证；不得将前两者冒充后两者。

## 5. 允许范围与禁止事项

允许：
- 修改 Phase 1 实现分支中的 Adapter/Core 必要代码、类型、projection、测试和文档。
- 如确有必要，提出 DSH 锁定版本升级建议；升级必须先报告影响，不得静默升级。
- 在独立工作树/修复分支提交修复，保持可审查、可回滚。

禁止：
- 不修改旧 main、不连接或迁移旧生产数据库。
- 不开始 Phase 2–5，不增加 DAG 高级合并拆分、提醒、批量整理、后台认知调度等新功能。
- 不改变记忆系统已敲定的语义、权限和人格/画像快照规则。
- 不使用被弃用 API 的新包装器/别名或新增 lint waiver。
- 不自动合并、不启动生产实例、不发起扩大范围的 PR。

## 6. 执行步骤与交付

1. 核验实际 DSH 锁定版本、类型/API、三个调用点和全仓新增弃用调用。
2. 对每个调用点选择符合 DSH 决策的 projection、增量事件或显式异步分页读取方式。
3. 实施最小修复并补齐第 4 节测试。
4. 运行 Phase 1 回归，报告完整命令、结果和环境边界。
5. 提交独立修复分支，并在 `agent-handoff/RESULT.md` 追加 Task ID: REFACTOR-009 的结果。

交付必须包含：
- 实际锁定 DSH 版本和使用到的受支持 API（附源码/类型位置）。
- 三个调用点分别如何迁移，projection 的恢复和增量维护方式。
- 全仓弃用 API 扫描结果。
- 测试矩阵、命令、结果、未验证项。
- 修复提交 SHA、变更文件、回滚办法。
- 若有无法安全迁移的 API 缺口，明确阻塞，不宣称完成。

本轮只完成 REFACTOR-009。完成后停止，等待主人和 Chat 审阅；不得自行进入 Phase 2。
