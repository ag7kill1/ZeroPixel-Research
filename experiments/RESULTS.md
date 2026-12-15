# ZeroPixel 统一实验索引 · Public Research v0.1

证据等级按实际验证的对象标注，彼此不能替代。**E0** 为审计、设计或工程测试，**E1** 为冻结数据上的确定性复算，**E2** 为真实模型的文本调用记录，**E3** 为有独立状态证据的桌面操作。一次 E3 只覆盖已验证的那一步。组间字节、Token、估算费用、最终入口命中和实际任务完成分别统计。

| 阶段及固定提交 | 研究目标与证据 | 主要结果 | 局限、失败及后续修正 |
|---|---|---|---|
| [001](../research/zp-exp-001/00-ZP-EXP-001-总报告.md) · e67ae5c | E1/E3 · KDE Wayland 下可读信号和动态变化 | Kate 欢迎页 608 节点，602 声明 Action，8 有 Text。新建、输入、保存有[快照与日志](../research/zp-exp-001/logs/) | 接口存在不代表有动作，焦点与窗口关系有缺口。当前树提供脱敏视图 |
| [002](../research/zp-exp-002/report.md) · #2 a79c54f | E1 · 最小充分信息，39 题 | Semantic 94,545 B，377/377 动作槽，静态完整证据 22/24。Visible 36,619 B，8/24 | 丢失空名称和零几何等证据。动态摘要不能补全为完整树。[逐题与失败](../research/zp-exp-002/results/) |
| [002B](../research/zp-exp-002b/report.md) · #3 7760e28 | E1 · 遮盖与按需恢复，新增 23 道留出题 | 静默省略静态留出，按需和扩查均为 9/14，中位成本 47,321 / 53,849 B。全量回退 14/14 | 禁止恢复字段后回退 10/14。未测模型推理。[失败样例](../research/zp-exp-002b/results/failures.jsonl) |
| [003](../research/zp-exp-003/report.md) · #4 7022ab7 | E1/E3 · 词法检索、记忆、增量与单次写入回读 | 997 节点，27 题。R1、R2 召回 0.667，R3 为 0.583 | 评测后脱敏导致 108 行中 96 行存在差异。拒答与路由有缺陷。[差异](../research/zp-exp-003b/results/reproduction_diff.json) |
| [003B 原版](../research/zp-exp-003b/report.md) · #5 63364d1 | E0/E1 · [独立于原轮的审计](../research/zp-exp-003b/audit.md)与 17 题 v2 | 初版 R3a/b hit@k 为 0.231，R1 为 0.385 | 中文查询与英文类别匹配及零分填充有误。原指标仅供追溯 |
| [003B fixed_v1](../research/zp-exp-003b/results/fixed_v1/VERIFICATION.md) · #6 a1a1a9d | E1 · 更正计时序、回退、差分与预算 | R1、R2、R3a/b 的 hit@k 均为 0.385，成本分别为 214.1、214.1、449.1、467.1 B/题 | 索引增加成本，未观察质量增益。语义污染仍难识别，v2 已曝光，只作诊断 |
| [旧接口](../research/llm-interface/VERIFICATION.md) · #7 5fc5917 / [Arch 联调](../research/llm-interface/live-smoke-report.md) · #8 391178c | E0/E2 · 模型适配、预算、会话隔离 | 模拟接口验证后一次真实请求，输入 11、输出 3 Token | 仅文本连通。旧说明见 [README.legacy](../research/llm-interface/README.legacy.md) |
| [004A Pilot-A](../research/zp-exp-004a-pilot/REPORT.md) · #9 0404d68 | E2 · 改写与语义路由，16 次请求 | G0/G1/G2 各选对 2/4。改写改变候选集合 | 原报告称候选未变有误。时间为事后推导，T05/T08 失败 |
| [Pilot-B](../research/zp-exp-004a-pilot-b/REPORT.md) · #10 7f746a8 | E2 · 检索宽度与决策驱动感知，16 次请求 | 初始命中 3/4、4/4、3/4，各组选对 3/4，B2 无扩查 | 权重扫描与评估重叠。B0/B2 费用差由缓存解释 |
| [Pilot-C](../research/zp-exp-004a-pilot-c/REPORT.md) · #11 3d6f9b7 | E2 · 8 题 × 3 个受控环境 × 3 组，121 次请求 | 各组选对 22/24、18/24、19/24。缺失时实际扩查 44/48 | 非法查询 6 次，C1 缺失环境首轮 insufficient 13 次。首项角色可区分 24/24 份列表，C2 无拒绝 |
| [独立审计](../research/audits/ZP-EXP-004A-PILOTS.md) · #12 affc2a2 | E0/E1 · 复核 A/B/C 和提出公共框架 | 96 个决策单元，153 次请求，106,043 Token，按历史定价估算 ¥0.226314960 | 仅 8 个不同任务。见[勘误](../research/llm-interface/ERRATA.md)与[失败行号](../research/llm-interface/verification/history.json) |
| [004B](../research/zp-exp-004b/REPORT.md) · #13 ecef713 | E2 · 自然检索，840 节点，48 个单元，63 次请求 | D0/D1/D1L/D2 正例选对 10、8、9、9（各 10 题），负例拒绝 1、1、1、2（各 2 题）。D2 两个单元扩查，一个恢复 | 原表 12 是全组题数。按当时协议区分 null 和 abstain。N02 漏选，N12 误接受。E3 仅限[拆分方向](../research/zp-exp-004b/split_semantics.json)，未执行 48 个 GUI 任务 |
| [UEF v0.1](../research/llm-interface/README.md) · #14 3f34755 | E0/E1 · 统一计划、执行、账本及评分 | 38 项测试，三种传输条件下合成请求一致，历史判分 96/96 吻合 | 模拟 live 仅为内存传输。[初版记录](../research/llm-interface/verification/TESTS.md) |
| [Arch 独立验收](../research/uef-acceptance/REPORT.md) · #15 b1f1f84 | E0/E1 · 异平台验收与方向敏感性 | 38/38。T08 原 2/15，按垂直拆分对应左右视图重算 7/15，总 74/96 → 79/96 | 仅敏感性，不回写原分。预算可行性结论见 #16 |
| [预算与联调准备](../research/uef-live-smoke/REPORT.md) · #16 b712373 | E0/E1 · [核算勘误](../research/uef-acceptance/ERRATA.md)、63 笔回放 | 已结算累计加当次预留，两种上界均通过，历史估算 ¥1.262820576 | 同一批 004B 调用，不重复计费。轨迹可行不保证未来不超限 |
| [UEF-Live-Smoke-001](../research/uef-live-smoke/REPORT-LIVE.md) · #17 f48627b | E2 · 单次真实 UEF 联调 | HTTP 200，选择 n1，233 + 10 Token，估算 ¥0.0006552 | 仅一次合成任务，按峰价估算，无实扣证明。[公开证据](../research/uef-live-smoke/evidence/) |

## 离线复核

见[公开入口](../README.md)。编号和 SHA 仅作历史标签。
