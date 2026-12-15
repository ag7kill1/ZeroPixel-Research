# research/zp-exp-003 — 渐进式 GUI 学习与语义内存

协议：[protocol.md](protocol.md)（v0.2，未改动，sha256 `3d0eac38…`）· 报告：[report.md](report.md) · 环境：[environment.json](environment.json)

## 状态

**离线证据轮（无 LLM）。** 本环境无法发起独立模型调用（无凭据、协议禁止、单会话不构成多模型），
因此本轮只做两件事：

1. 在**真实捕获的 AT-SPI 树**上做离线证据-成本对照（R0/R1/R2/R3、索引预算、记忆污染）；
2. 做一次**真实 GUI 可行性**验证（AT-SPI `EditableText` 写入 + `Text` 回读）。

所有涉及 Token、模型调用次数与任务成功率的结论均为**未测**。成本单位是 UTF-8 字节。

## 目录

```
protocol.md        协议原文（冻结）
report.md          最终报告（RQ1–RQ8 逐项判定）
environment.json   环境/能力/限制（脱敏）
tasks/             冻结的任务集与真值（模型可见部分与评测器部分分离）
configs/           freeze.json：冻结时间、树哈希、任务哈希、真值修订
scripts/           采集、冻结、评测、GUI smoke test
logs/              原始采集：树快照（前后两份）、动作集、smoke 日志
memory/            （本轮为空：无 LLM 语义提炼产物）
results/           retrieval.csv / budget.csv / corrupt.csv / summary.json
```

## 复现

```bash
python3 scripts/p0_environment.py      # P0 环境
python3 scripts/build_tasks.py         # 冻结任务集（会写 configs/freeze.json）
python3 scripts/offline_eval.py run    # R0–R3
python3 scripts/offline_eval.py budget # 索引预算扫描
python3 scripts/offline_eval.py corrupt# 记忆污染
python3 scripts/gui_smoke.py           # 真实 GUI 写入/回读
```

依赖：Python 3 + GObject Introspection（`Atspi-2.0`）、`busctl`/`gdbus`。采集脚本复制自
`research/zp-exp-001/scripts/`，见 [scripts/PROVENANCE.md](scripts/PROVENANCE.md)。

## 本轮关键数字

| 项 | 值 |
|---|---|
| 冻结树 | 997 节点 / 380–479 KB |
| 任务 | 27（cold 10 / reuse 8 / heldout 5 / negative 3 / ambiguous 1） |
| R0 原始快照 | 召回 1.0，401 KB/任务 |
| R1 全局检索 | 召回 **0.667**，**291 B/任务** |
| R2 +记忆 | 召回 0.667，238 B/任务（命中 6/27） |
| R3 +模块索引 | 召回 0.583，6.8 KB/任务（**负收益**） |
| 增量 diff | 2,243 B vs 380,539 B（**0.59%**） |
| 负例拒绝 | 0/4（词法无法表达"不存在"） |

## 未完成 / 未测

- RQ4（任务相关摘要）、RQ5（伴随学习净收益）、RQ7（操作组合）：需 LLM 或需应用支持；Kate 无选区格式能力，RQ7 无法构造。
- RQ8 的"错误记忆恢复"：未实现校验回退，只测到污染会降低成功率。
- 第二应用 / GTK / Electron：未做。
- 真实 Token 与任务成功率：未测。
