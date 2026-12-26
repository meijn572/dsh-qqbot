# REAL-TRIAL-002 · 真实导出回放准备

基线 `real-trial-001-bge-sol-low@6d14745bc795bc6aa913400e9f521b6105072a9d`。本目录提供离线准备和保护组件，尚未开始真实回放。生产逻辑保持原样。

## 主人操作

1. 在 companion 目录运行 `node experiments/real_trial_002/setup.mjs`。本机已经完成这一步。将一个主动导出的 ChatGPT ZIP 放入 `.state/real-trial-002/inbox/`。也可只放解压的 conversations.json 或 conversations-000.json 等分片，二选一。不要在 GitHub 或聊天中上传文件。无需提供 Memory summary。
2. 在 Windows 双击本目录的 `login.cmd`，在本机浏览器打开终端打印的链接，自行核对并决定是否授权。它调用项目已有的 `scripts/chatgpt.mjs sign-in`，不会启动推理。不要发送链接、令牌、账号截图或授权文件。若提示套餐不可用，停止。
3. 告知工程方已就绪。请勿自行启动普通试用 Host，普通入口未接入本次限额保护。如希望排除某些主题或指定留出会话，可在读取前说明。若要缩小数据接触范围，可以只提供所选会话的完整 JSON 数组。

## 本机准备协议

私有根目录为 companion 下的 `.state/real-trial-002/`，沿用 Git 忽略规则。该目录只放在受控本机，禁止提交、云同步或公开分享。setup 将 run 标为 GPT 专用目录，单独准备 Home、Profile、Agents 和 Workspace。认证由原生脚本在 run 下保存。导入素材、初始库和对照答案均在 run 之外。

以下命令从 companion 运行，编号只是格式示例。先在本机审阅所选主题是否低敏。不要把本地目录清单或脚本输出中的私人信息发到远端。

```powershell
$kit = 'experiments/real_trial_002'
python -B -X utf8 "$kit/prepare.py" catalog
python -B -X utf8 "$kit/prepare.py" freeze --test C00003 --history C00001 C00002 --turns 6
python -B -X utf8 "$kit/prepare.py" build
```

- catalog 只读取 inbox 中显式提供的文件。ZIP 不解压到文件系统，选中 JSON 解压后合计上限 512 MiB。导出树沿 current_node 追溯父链。跳过隐藏、系统、工具、非公开收件人、推理及空消息。含附件、不可还原的多模态、缺时间或有歧义的会话不用于本轮。目录文件仅列本机编号、起点、用户条数和首条用户文字前 100 字。先用时间与主题取样，不能查看留出答案后调参。
- freeze 从会话开头取完整问答前缀。T 取会话创建时间和路径最早原话的较早者，毫秒精度。历史遇到首条创建或已知更新时间达到 T 的消息即停止，保守丢弃其后缀。检测跨会话共享消息 ID。导出若无编辑时间、历史分支或使用新 ID 复制了内容，不能仅靠这些规则证明无穿越，须人工复核。历史、问题、旧答案分别保存为 split 下 history、questions、reference 三份 JSON。历史认知整理阶段只用 history。原回复仅在回放完成或出现分岔需判定时本地打开，禁止输入 Host。
- 工程方根据历史整理私有根目录的 nodes.json，形如 `{"nodes":[{"key":"a","text":"…","ranges":[["C00001",1,2]]}],"edges":[]}`。范围为单个会话已保留消息的 1 起始闭区间，长段依 Core 原话视窗拆分。边为父、子 key 二元数组。必须人工确认材料支持，不凑数。build 只读历史与节点计划，经 Core.capture、memory.read、cognition.create、graph.link 入库，核对证据、外键、完整性和 v10 后发布 initial。输出已有则停止，运行前复核 manifest、seed 中的摘要。只将静止初始库的独立副本用于 run，禁止覆盖既有库。
- 本轮只用通用中文初始提示，原 GPT 模型、提示及记忆状态未知。后续输入如果依赖旧回复且新上下文不成立，标注分岔，必要时停止。不要改写问题。该比较适合逐轮观察，无法单独证明长期体验优劣。

## 在线前必须完成的接线

当前没有已授权模型目录或真实材料，不提供无保护的在线启动命令。只有主人确认后才能继续。不可从其他客户端取得授权。

1. 使用已有本地模型目录设置 COMPANION_BGE_DIR。隔离 Host 以 observed_core.py 作为 coreEntry，不修改 Core。试验入口在进入 Windows 阻塞式标准输入前加载已有 numpy、tokenizers，允许已有模型目录的 deps 提供依赖。只使用项目验证过的本地目录。生产 Core 做权重、词表校验。每次都要清除旧就绪证明的影响，核实 vector.json 属于本次进程、版本正确、readyCount 正数、pendingCount 为零，最多等 900 秒。计划记录 plans.jsonl 只能证明计划生成，须用实际请求中出现的帧核对交付。查询向量仍同步编码。
2. 在隔离试验运行器中使用项目 createProvider 和真实订阅目录，以 limit.mjs 的 sol 唯一匹配 GPT-6.2 Sol 和 low。实际 ID、普通对话低档及 reviewEffort=low 必须复核，禁用其余路由、自动重试和辅助任务。guard 的 send 和 record 必须绑定同一实例，分别接到实际发包和 usage 写入，限制单 Host 单 Session。检查既有 usage 为空及无其他发包路径。槽位文件在发送前独占创建，失败也保守占位。实际用量另按供应方 usage 记录，不能以槽位代替。未接通和验证前不启动回放。
3. 目标 6～10 次，硬上限 12 次，含工具续轮。N3/E3/G3、B25、K32、4096 不变。按真实实际回答逐轮分析。运行完成后在私有根目录提供 observations.json，含 summary 和 turns。每项记录原问题 mid、reply、diverged、notes、trace（检索、交付、工具、耗时及实际用量）。执行 `python -B -X utf8 experiments/real_trial_002/compare.py` 输出 comparison.html。它按冻结 ID 核对顺序，转义文本，阻止远程图片和脚本。没有真实回答不生成正式对照页。

## 离线验收

```powershell
python -B -X utf8 experiments/real_trial_002/test_prepare.py
node experiments/real_trial_002/limit.test.mjs
# 已设置 COMPANION_TEST_DSH、COMPANION_TEST_PYTHON、COMPANION_BGE_DIR 后
node experiments/real_trial_002/check.mjs
```

8 项合成测试通过，覆盖编辑路径、隐藏/空内容、分片、截止点、重复来源、证据和边、失败回滚、对照页转义。模拟传输验证错误模型、档位、缺少就绪证明、跨实例第 13 次阻断。DSH 0.3.0-rc.2 临时模拟宿主和真实本地 BGE-small-zh-v1.5 验证 1 条合成原话就绪。仅验证运行条件；真实库、真实账号、真实请求、模型使用记忆的表现均未验证。
