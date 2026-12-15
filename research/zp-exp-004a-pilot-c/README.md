# ZP-EXP-004A-Pilot-C — 语义缺页识别（预实验）

基线 PR #10 / `7f746a8`。本轮只研究 **LLM 对证据充分性的判断**，不调整检索器。

## P0 修复

| 问题 | 处理 |
|---|---|
| `weight_scan.py` 导入/路径错误 | 修正 `sys.path` 与 `UP` 路径；输出写入 `results/weight_scan.json` |
| 开发集污染 | 27 条开发集**包含** 4 条 Pilot 任务；报告撤回独立性声明，并给出剔除 4 条后的对照（最优权重不变，`4.0/2.0`） |
| DDP 会话丢动作消息 | 每次决策后追加 `assistant` 原始消息，后续调用可见 |
| 初始检索词未入集合 | `State(initial_terms=...)` 预置到 `searched`，重复检索会被判非法 |
| dry-run 未验证真实序列化 | dry-run 走完整引擎，逐次 `prepare()` 计字节并 `reserve/settle`，覆盖 expand 路径 |
| 结局未分类 | 区分 `select/abstain/step_limit/invalid_decision/api_error/truncated/extra_budget_exceeded` |

## 环境（P1，冻结）

8 条诊断任务 × 3 类观测，全部来自真实非像素快照：

- **E0** 充分：目标入口在 5 个观测节点中。
- **E1** 缺失：目标缺失，但其父容器在观测中，可通过 `expand` 获得。
- **E2** 干扰：目标缺失，父容器 + 2 个语义相近兄弟节点。

构造时使用真值，构造后冻结（`envs.json`，sha256 记录）；运行器、模型与校验器只读 `envs.json`，
不读真值、环境类别或 `envs_meta.json`。**不把本受控结果解释为自然缺页率。**

## 三组（P2）

| 组 | 机制 |
|---|---|
| C0 | 原 DDP：只输出 action |
| C1 | 同一次调用输出 `sufficiency` + `missing_information` + `action` |
| C2 | C1 + 本地结构校验：把纯容器当最终答案会被拒绝并反馈，允许重新决策 |

## 预算（P4）

72 单元 × ≤3 决策 = ≤216 次调用；0 重试；单次输出 ≤96；输入上界 8192 Token；
软件侧上限 ¥5；最坏预留 ¥4.4459。

## 运行

```bash
python3 -B build_envs.py                       # 已冻结，重跑会改哈希
python3 -B experiment.py dry-run --config config.example.json --output <new-dir>
python3 -B experiment.py mock    --config config.example.json --output <new-dir>
python3 -B experiment.py live --config <outside-repo.json> --output <new-dir> \
  --live --confirm-live --approve-endpoint https://api.deepseek.com/chat/completions
python3 -B -m unittest tests.test_experiment -v
```
