# ZP-EXP-003B 审计：EXP-003 的缺陷核验与复现差异

- 上游：PR #4 / `experiment/zp-exp-003` / head `7022ab7`
- 审计日期：2026-12-11
- 原则：**不覆盖上轮文件**；上轮报告作为历史保留；本文件的每条结论都有文件哈希或命令输出支撑
- 冻结哈希：[configs/freeze_p0.json](configs/freeze_p0.json)
- 复现差异原始记录：[results/reproduction_diff.json](results/reproduction_diff.json)

---

## 1. 复现结果（P0）

在临时副本 `_repro/003` 中用**已冻结的**树、queries、truth 复跑原脚本（未运行 `build_tasks.py`，未改任何冻结文件）。

| 产物 | 行数 | 与冻结版差异 |
|---|---|---|
| `budget.csv` | 5 | **0 行** |
| `corrupt.csv` | 6 | **0 行** |
| `retrieval.csv` | 108 | **96 行**（仅 `bytes` / `cum_bytes` 两列） |
| `summary.json` | — | R0 总字节 `10,829,349` → `10,827,567`；R1/R2/R3 的召回与 R1 字节不变 |

### 差异根因（新发现，记为 F9）

**不是随机性。** 具体链条：

1. 我在 EXP-003 评测**跑完之后**，为脱敏把 `logs/tree_frozen.json` 里的 `/home/<user>` 替换成了 `~`（19 处）。
2. 冻结的 `results/retrieval.csv` 因此对应的是**脱敏前**的树；而仓库里冻结的树是**脱敏后**的。
3. R0 整棵树的序列化少了 66 B（`401,087 → 401,021`），累计列随之平移。

即：**结果与输入不再匹配**，违反可复现性。R1/R2/R3 不受影响（它们只投影 name/desc/path，不含那段文本）。

**哈希种子不是原因**：`PYTHONHASHSEED=1` 与 `2` 两次运行，108 行中 0 行差异。

**另有口径问题**：R0 的 payload 里包含评测过程加的 `module` 字段（`load()` 给每条记录写了 `r['module']`），它不是原始树的一部分。003B 的 R0 改为**显式字段投影**（path/role/name/description/states/actions/text/extents），不再混入评测元数据。

---

## 2. F1–F8 逐条核验

| ID | 指控 | 核验 | 结论 |
|---|---|---|---|
| F1 | `learn_memory()` 先读全部 cold 查询与答案，再评估 cold | 代码顺序确为 `mem = learn_memory(...)` → `evaluate('R2', ..., mem=mem)`；`learn_memory()` 遍历**所有** cold 任务 | **成立** |
| F2 | 写入记忆时用 `acceptable_paths` 选正确节点（oracle 监督） | `learn_memory()` 内 `if recs[i]['path'] in t['acceptable_paths']` | **成立** |
| F3 | 索引塞入全部菜单项名称与路径，20,229 B，硬编码菜单路径 | `build_index()` 存 `items` + `paths`；`summary.index_bytes_full = 20229`；`module_of()` 硬编码 `0.0.10.` | **成立** |
| F4 | `cmd_budget()` 只在加入前检查既有用量，导致超限 | `budget.csv` 中 cap=1024 档实测占用 3,573 B；cap=2048 档同为 3,573 B | **成立**（超限 2.5–3.5 倍） |
| F5 | 负例 0/4 的表述与任务集不符；`expect=found` 先于 T27 分支导致其不可达 | 负例实为 3 条（T24–26）+ 歧义 1 条（T27）；`evaluate()` 中 `if t['expect']=='found'` 在 `elif tid=='T27'` 之前，而 T27 的 `expect` 就是 `found` → T27 分支**永不执行** | **成立**（两处） |
| F6 | 记忆命中直接返回旧节点，无校验/回退；污染单种子 | `evaluate()` 命中即 `payload = hit['line']`；`cmd_corrupt()` 固定 `seed=42` | **成立** |
| F7 | 增量差分只验证一次文本写入 | 只对比了 `tree_frozen` vs `tree_after_edit`，无重建校验、无增删/重建/基准失效用例 | **成立** |
| F8 | 无真实模型调用、无端到端成功率 | 报告已标注未测；无模型适配器 | **成立** |

**F5 补充**：报告正文写的"负例 0/4"把 3 条负例与 1 条歧义混在一起，而汇总表里 `negative_correct` 的分母其实是 3。这是**口径错误**，不是数字造假。

---

## 3. 比协议更严的一处自查

协议 §1 末尾指出："同名节点并不必然等价或可执行"。我在 003 里把"规范化名称相等"直接当作正确——这一点在 003B 中改为：

- 只用于**证据命中**（候选是否包含目标入口），不宣称可执行；
- 记忆写入后必须经 `verify_entry()` 检查 path/name/role/状态；
- 报告里单独标注"名称相等 ≠ 语义等价"，并把它列为残余风险（见 [report.md](report.md) §5）。

---

## 4. 修正后的口径（003B 采用）

| 项 | 003 | 003B |
|---|---|---|
| 学习顺序 | 先学后评 | 逐任务：检索 → 冻结结果 → 评分 → 用**本次返回**更新 |
| 学习器可见真值 | 是（oracle） | **否**；oracle 单列为 `Oracle` 组 |
| 索引内容 | 菜单项名称+路径（20 KB） | R3a 仅模块名；R3b 仅分类名+引用 id（**241 B**） |
| 预算检查 | 加入前检查 | 完整序列化后检查，超限断言失败 |
| 评分 | 单一 success | hit@1 / hit@k / MRR + 负例拒绝 + 歧义专项 |
| 记忆校验 | 无 | 存在性校验 + 全局回退 |
| 差分字段 | name + text_chars | 8 个字段的完整投影 |

---

## 5. 未做的审计项

- 未逐行重读 003 的全部 27 条任务语义（只核验了统计口径与代码路径）。
- 未验证 PR #4 之外的分支（#2/#3 未触碰）。
- 未复现 003 的 GUI smoke（当时是 PASS，本轮重新跑过一次同类写入验证，见 report §4）。
