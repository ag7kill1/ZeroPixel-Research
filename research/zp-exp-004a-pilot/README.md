# ZP-EXP-004A-Pilot — 真实模型预实验（工程实现）

探索性预实验：在**同一棵冻结诊断树**上比较三种检索策略，只验证"接口能否支撑分组对照"，
不作为研究结论。严格非像素，本轮不执行任何 GUI 操作。

## 分组

| 组 | 检索方式 | LLM 调用 |
|---|---|---|
| G0 | 原始意图 → 全局 BM25 top-5 | 仅最终决策 |
| G1 | LLM 改写检索词 → 全局 BM25 top-5 | 改写 + 决策 |
| G2 | 同一改写结果 → 极简专家内存路由 → 定向 BM25 top-5（空则回退全局） | 改写 + 决策 |

G1/G2 共用**一次**改写调用（同一提示、同一规则），候选上限 K=5，最终决策提示逐字节相同。
G2 的专家内存 166 B（类别 → 模块名），不含步骤、答案或节点 id。

## 任务

来自 EXP-003 的**诊断集**（非正式留出集），4 条不同功能意图：T01 保存 / T05 查找 / T07 撤销 / T08 拆分。
`tasks.json` 只含 id 与意图；`tasks_truth.json` 仅评分器读取，不进入任何提示。

## 调用预算

4 次改写 + 12 次决策 = **16 次**（上限 20），0 重试，单次输出 ≤64 Token，总输出 ≤1024。
估算上限（峰值价 × 8.0 汇率上界）：¥0.79872，配置上限 ¥5.00。

## 运行

```bash
python3 -B pilot.py dry-run --config config.example.json --output <new-dir>
python3 -B pilot.py mock    --config config.example.json --output <new-dir>
python3 -B pilot.py live --config <outside-repo.json> --output <new-dir> \
  --live --confirm-live --approve-endpoint https://api.deepseek.com/chat/completions
python3 -B -m unittest tests.test_pilot -v
```

`live` 需 `DEEPSEEK_API_KEY` 环境变量；本目录不保存任何凭据，日志 payload 策略为 `none`。

## 记录内容

`pilot_summary.json`：分组候选召回、最终选择是否正确、路由回退次数、调用数与账单。
`events.jsonl`：每次调用的 purpose、请求字节、usage（输入/输出/缓存命中）、延迟、估算费用；
`pilot_rewrite` / `pilot_result` 事件记录检索词、类别、候选 id、最终选择。

## 状态

- 工程：dry-run / mock 通过；真实调用**待授权**。
- 不做的事：不跑正式留出集、不执行 GUI、不把本轮小样本当研究结论。
