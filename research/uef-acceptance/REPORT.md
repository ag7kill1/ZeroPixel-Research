# UEF v0.1 — Arch Linux 独立验收报告

- 日期：2026-12-13（Asia/Shanghai）
- 基线：PR #14 / `3f347551194bbdb91fb218cf3038fc14cbd92e72`
- 环境：Arch Linux / 内核 7.2.14-arch1-1 / Python **3.14.10**
- 约束：未调用付费 API、未修改历史实验、未合并 main

---

## 0. 方法与对象

在独立目录 clone 仓库并用 `git fetch` 取得 `refs/pull/{8,9,10,11,14}/head`，确认四个固定提交的 Git 对象齐备：

```
3f34755 commit   3d6f9b7 commit   7f746a8 commit   0404d68 commit
```

`git checkout 3f34755` 后在 `research/llm-interface/` 下执行全部验收命令。历史复核依赖 `git cat-file` 读取三个固定提交的原始 blob，未执行旧代码、未改写旧标签。

---

## 1. 单元测试（38 项）

```
$ python3 -B -m unittest discover -s tests -v
Ran 38 tests in 0.511s
OK
```

覆盖：清单/冻结、检索、DDP 决策、容器拒绝、预算、账本封存、未知 Usage、非法决策、断点续跑、导出、历史复核。**38/38 通过**（原始输出：[evidence/tests.log](evidence/tests.log)）。

---

## 2. 历史复核

```
$ python3 -B -m uef.history history-check.json
{'version': 'uef-0.1', 'units': 96, 'calls': 153, 'tokens': 106043,
 'estimated_cny': '0.226314960'}
```

与 README 预期（96 单元 / 153 调用 / 106,043 Token）**完全一致**。[evidence/history.log](evidence/history.log)

复核口径核对：A 的单元来自 `live_summary.json` 的 `tasks` 字段（该文件没有 `rows`），B/C 来自 `rows`；历史实现对两者做回退，结果正确。

---

## 3. freeze → dry-run → mock → score → export

四条命令按 README 顺序在新建私有目录执行，全部退出码 0：

| 步骤 | 结果 |
|---|---|
| freeze | 清单摘要 `7f9fdf9b…`，3 单元 / 6 次计划调用上限 8 |
| dry-run | `finished 3 / 3`，不产生传输 |
| mock | `finished 3 / 3`，5 次模拟传输，`completed` |
| score | `accuracy_all_planned = 1.0`，`correct_selection = 2`，`correct_refusal = 1` |
| export | `events_sha256`、`ledger`、`manifest` 与 score 一致 |

---

## 4. 独立复算（不信任框架自报）

自写 [verify.py](verify.py) 从 `events.jsonl` 重算并与框架输出对账：

| 项 | 复算 | 框架 | 一致 |
|---|---|---|---|
| 调用数 | 5 | 5 | ✅ |
| prompt / completion | 200 / 60 | 200 / 60 | ✅ |
| 费用 | 0.0010560 | 0.0010560 | ✅ |
| 正确选择 / 正确拒答 | 2 / 1 | 2 / 1 | ✅ |
| seal 摘要 | `digest(events)` | seal.json | ✅ |
| share `events_sha256` | `digest(public)` | share | ✅ |
| ledger | `digest(full events)` | share.ledger | ✅ |
| 重复 score | 两次输出逐字节相同 | — | ✅ |

**注**：完整性摘要是对**规范化事件对象**取 SHA-256，不是对 `events.jsonl` 原始字节。初次用 `sha256sum` 对照会"不符"，属口径误解，非缺陷；建议 README 明写这一点（已列为问题 I-2）。

---

## 5. 中断、未知 Usage、非法决策与续跑

| 行为 | 验证 |
|---|---|
| 预算中断保留分母与事件 | `test_budget_abort_keeps_denominator_and_events` ✅ |
| 键盘中断封存部分运行 | `test_keyboard_interrupt_seals_partial_run` ✅ |
| 未知 Usage 保留未结预留 | `test_unknown_usage_preserves_reservation` ✅ |
| 封存/回放/真值/导出 | `test_replay_seal_truth_and_export` ✅ |
| 对**已完成**目录续跑 | 正确拒绝，`rc=1`，`ValueError: resume needs a clean, settled offline unit boundary` |

[evidence/resume.log](evidence/resume.log)

---

## 6. live 接入点与安全约束

**现状**：CLI 只有 `history/freeze/run/score/export`，`run` 的 live 模式要求注入 `live_adapter`，且：

- `mode == "live"` 时必须**没有**模拟响应夹具，适配器自身 `.live is True`；
- 预算用 `BudgetController`，live 时用真实 UTC 时钟；
- 代码中没有任何读取密钥、发起网络或付费 CLI 的路径；
- 端点由适配器 `endpoint` 决定，无需 CLI 批准参数（与旧 smoke 入口不同）。

**最小联调方案（建议，本轮未执行）**

1. 在仓库外写一个私有脚本：从 `DEEPSEEK_API_KEY` 环境变量构造 `DeepSeekAdapter(base_url, HTTPSTransport(endpoint, approved_endpoint=..., confirmed=True, api_key=...))`。
2. 用一份**已确认**的 pricing（今日官方价 + 有效窗口 + 输入上界）冻结 spec，`limits.max_calls=1`、`max_retries=0`、`max_total_output=32`。
3. 先 `freeze` 再 `run live`，只跑 1 个单元；`score` 与 `export` 照常。
4. 全过程不提交密钥、不提交原始提示/响应；只发布 share 投影。
5. 联调前先决定输入上界口径（见 I-1），否则 `input_token_ceiling` 只能填模型上限，单次预留会远超预算。

---

## 7. 用 UEF 承载 EXP-004B 四组的评估

| 004B 概念 | UEF 对应 | 可行性 |
|---|---|---|
| 840 节点快照 | `spec.nodes`（id/parent/name/role/description/module/enabled/actions/access） | ✅ 字段齐全 |
| D0 完整投影树 | 单单元 `initial` = 全部 840 个 id，`steps=1` | ⚠ 可表达，但预算不可行（见下） |
| D1 / D1-L | `initial` = 冻结检索的 top-5 / top-15 | ✅ |
| D2 | `steps=3`、`extra=2`、`reject_containers=false` | ✅ |
| 共享改写 | 清单的共享改写引用绑定同一任务/意图/重复 | ✅ |
| 提示词 | UEF 自带协议（`report` 开关控制 sufficiency） | ⚠ 需确认与 004B 的"无 sufficiency"一致 |
| 检索器 | 复用 3d6f9b7 的 WeightedIndex，字段权重冻结 | ✅ 与 004B 相同 |
| 预算 | `BudgetController` 对**每次调用**按全局 `input_token_ceiling` 预留 | ❌ D0 不可行 |

**D0 的预算障碍**：D0 单次请求约 118 KB；若 `input_token_ceiling` 取模型 1M 上下文，单次预留约 ¥2.4，12 次即 ¥28.8 ≫ ¥5；若取 118k，84 次调用仍 ≈ ¥24。004B 通过"逐请求字节上界"绕开，但 UEF 文档明确写"输入 Token 上界必须另行确认，**不能从请求字节推定**"。这是**协议级冲突**，不是实现 bug：

- 方案 A：用真实 tokenizer 对 D0 请求分词，得到每请求上界，再扩展 UEF 支持 per-request ceiling（需评审）；
- 方案 B：缩减 D0 任务数（例如 2 条），使全局 ceiling 预留可行；
- 方案 C：D0 改用分块/分段观测，但那不再是"完整树"，必须改名。

**结论**：UEF v0.1 可以承载 D1/D1-L/D2，**不能原样承载 D0**；在解决 I-1 前不建议把 004B 迁入。

---

## 8. 拆分方向语义的敏感性分析（不覆盖原评分）

004B 的实测结论：`水平拆分` = 上下堆叠，`垂直拆分` = 左右并排（依据分割线方向）。Pilot-B/C 把「左右两个视图」映射到「水平拆分」是错的。

对 96 个历史单元做**只读敏感性分析**（[sensitivity.json](sensitivity.json)）：

| 项 | 值 |
|---|---|
| 历史单元 | 96 |
| 原始正确 | 74（**0.771**） |
| 涉及 T08 的单元 | 15 |
| T08 原始正确 | 2（水平拆分 2 次） |
| T08 按修正语义正确 | **7**（垂直拆分 7 次） |
| 全量修正后 | 79（**0.823**，+5.2pp） |

T08 的选择分布：垂直拆分 7、拆分视图 5、水平拆分 2、左侧拆分视图 1。其中「拆分视图」是两者的共同上级菜单，按 004B 规则仍只能算中间进展。

**本分析只用于勘误说明，不改写任何历史分数。** 是否发布勘误由研究负责人决定；若要发布，建议同时说明"水平/垂直"的命名歧义来自分割线方向，而非模型错误。

---

## 9. 发现的问题

| ID | 级别 | 问题 | 建议 |
|---|---|---|---|
| I-1 | 高 | 预算按全局 `input_token_ceiling` 预留，与"不能用字节推定上界"联合导致大观测实验（D0）无法在 ¥5 内运行 | 先决定 per-request ceiling 的合规实现（tokenizer 或评审通过的显式上界），再迁移 004B |
| I-2 | 低 | 完整性摘要对规范化事件取哈希，README 未明说，易被误判为"文件哈希不符" | README 加一句口径说明 |
| I-3 | 低 | 历史复核对 A 的 `tasks` 字段做隐式回退，缺字段时的行为未文档化 | 在 ARCHITECTURE 或 README 注明 |
| I-4 | 低 | live 模式无 CLI，端点批准由适配器负责，与旧 smoke 的 `--approve-endpoint` 不一致 | 文档写明两种入口的安全边界差异 |
| I-5 | 中 | CLI `run` 的错误以异常栈呈现（续跑拒绝、预算停机），退出码可用但信息不友好 | 捕获后输出单行原因，保留 rc！=0 |

未发现需要立即重构的缺陷；本轮按约束只报告。

---

## 10. 复现

```bash
git fetch --no-tags origin refs/pull/14/head
git checkout 3f347551194bbdb91fb218cf3038fc14cbd92e72
cd research/llm-interface
python3 -B -m uef.history history-check.json
python3 -B -m unittest discover -s tests -v
mkdir local-runs
python3 -B -m uef freeze fixtures/spec.json fixtures/truth.json fixtures/responses.json local-runs/plan.json
python3 -B -m uef run dry-run local-runs/plan.json fixtures/responses.json local-runs/dry
python3 -B -m uef run mock    local-runs/plan.json fixtures/responses.json local-runs/mock
python3 -B -m uef score local-runs/plan.json local-runs/mock fixtures/truth.json local-runs/score.json
python3 -B -m uef export local-runs/plan.json local-runs/mock local-runs/share.json
```
