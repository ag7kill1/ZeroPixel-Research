# research/zp-exp-003b — EXP-003 的修正实验

协议：[protocol.md](protocol.md)（v0.1）· 审计：[audit.md](audit.md) · 报告：[report.md](report.md)
上游：PR #4（`experiment/zp-exp-003`，head `7022ab7`）

## 这是什么

对 EXP-003 的**修正与审计**，不是新机制。逐条修复了协议列出的 F1–F8，并额外发现 F9（结果与冻结输入不匹配）。

## 状态

**P0/P1 完成，P2/P3 未做。fixed_v1 代码修复已复跑，见 [results/fixed_v1/VERIFICATION.md](results/fixed_v1/VERIFICATION.md)。**

- P0：复跑上游并比对 → `budget.csv`/`corrupt.csv` 完全一致；`retrieval.csv` 96 行差异，根因是评测后脱敏改动了树文件（66 B）。
- P1：按时间学习、学习器不读真值、极简索引（241 B）、硬预算、负例/歧义分开评分、校验+回退、diff 重建。12 条回归测试全通过。
- P2：**未测**——无授权模型会话；`scripts/model_adapter_stub.py` 只定义接口并显式拒绝。
- P3：未做。

## 关键数字（新留出集 17 条，单位 UTF-8 字节）

| 组 | hit@k | B/任务 |
|---|---|---|
| R0 原始快照 | —（证据包含 1.0） | 197,338 |
| R1 全局 BM25 | **0.385** | **223** |
| R2 +按时间记忆 | 0.385（命中 0/17） | 223 |
| R3a +原生模块索引 | 0.231 | 429 |
| R3b +极简分类索引 | 0.231 | 437 |
| Oracle 上界 | 0.385（命中 0） | 223 |

- 旧开发集 R1 = 0.667 → 新留出集 **0.385**：003 的命中率是调参后的乐观值。
- diff：4,045 B vs 401,041 B（**1.0%**），重建逐字段正确。
- 语义污染不可检出（0 回退，hit@k 0.308→0.169）；结构污染可检出并回退。

## 复现

```bash
cd research/zp-exp-003b
python3 scripts/build_tasks_v2.py          # 冻结 17 条留出任务（已冻结，重跑会改哈希）
python3 scripts/corrected_eval.py run      # R0/R1/R2/R3a/R3b/Oracle
python3 scripts/corrected_eval.py budget   # 硬预算档 0/1024/2048/4096/8192
python3 scripts/corrected_eval.py corrupt  # 语义/结构污染 × 5 种子 × 校验开关
python3 tests/test_corrected.py            # 12 条回归断言
```

依赖：Python 3.12+、`scripts/retrieval.py`（复制自 003，见 `scripts/PROVENANCE.md`）。

## 目录

```
protocol.md  协议原文（冻结，sha256 10efb6d9…）
audit.md     F1–F9 核验、复现差异与根因
report.md    RQ1–RQ8 + 机制建议 + 验收清单对照
configs/     freeze_p0.json（上游哈希）、freeze_v2.json（新任务集哈希）
tasks/       queries_v2.json / truth_v2.json（模型可见与评测器分离）
scripts/     build_tasks_v2 / corrected_eval / model_adapter_stub / retrieval
tests/       test_corrected.py（12 断言）
results/     corrected*.csv/json、budget、corrupt、reproduction_diff.json
logs/        运行日志
```

## 不能说的

- 不能说任何机制提升了任务成功率（无 LLM、无端到端执行）。
- 不能说 0.385 是"检索极限"——它只是 BM25 + 字符二元组 + 17 条任务的结果。
- 不能把字节当 Token。
- 名称相等 ≠ 语义等价（见 report §5）。
