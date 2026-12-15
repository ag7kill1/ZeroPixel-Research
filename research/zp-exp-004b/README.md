# ZP-EXP-004B — 自然观测下的决策驱动感知

基线 PR #11 / `3d6f9b7`。12 条**全新**任务（不复用 A/B/C，也不复用参与调参的 27 条），四组对照：

| 组 | 观测 | 决策 |
|---|---|---|
| D0 | 完整投影树（840 节点，字段与压缩组一致） | 1 次 |
| D1 | 冻结检索器 Top-5 | 1 次 |
| D1-L | 冻结检索器 Top-15 | 1 次 |
| D2 | Top-5 + DDP（select/search/expand/abstain） | ≤3 次，≤2 次额外获取 |

无 sufficiency 字段、无专家内存、无持久记忆、无第二模型。

## 冻结物

- `logs/tree_frozen.json`（840 节点，sha256 见 `configs_freeze.json`）
- `tasks.json` / `tasks_truth.json`（真值仅评分器读取）
- `retrieval_config.json`（沿用 Pilot-B，未调整）
- `split_semantics.json`（真实 AT-SPI 验证：水平拆分=上下堆叠，垂直拆分=左右并排）

## 预算

逐请求保守预留（UTF-8 字节 ≥ Token，D0 单次约 118 KB）：
12 任务 × 4 组 + 12 次改写，最多 84 次调用；估算总额 ¥3.68 ≤ ¥5。

## 运行

```bash
python3 -B experiment.py dry-run --config config.example.json --output <new-dir>
python3 -B experiment.py mock    --config config.example.json --output <new-dir>
python3 -B -m unittest tests.test_experiment -v
```
