# ZP-EXP-004A-Pilot-B — 决策驱动的按需感知预实验

基线：PR #9 / `0404d68`。探索性预实验，不作为研究结论；严格非像素，**不执行 GUI 操作**。

## 相比 Pilot A 的修正

| 缺陷 | 处理 |
|---|---|
| mock 响应顺序与真实调用顺序不一致 | 由**同一个 planner** 驱动 dry-run / mock / live；mock 文本按 planner 顺序生成，测试断言 24 次调用全部命中 |
| 无意义的函数自比较测试 | 换成行为断言：逐词合并的并集性质、名称权重排序、计划顺序、中断保留日志 |
| 耗时口径混乱 | 分离 `local`（本地处理）、`provider_round_trips`（模型往返）、`end_to_end`（墙钟） |
| 决策输出未严格校验 | 校验 action、id 是否已观察、query 形状/长度/重复、expand 重复、额外获取预算 |
| 中断丢日志 | 抛出 `BudgetStop`/异常时仍 `finalize(status="incomplete")`，已写事件保留 |
| 覆盖旧结果 | 新目录 `zp-exp-004a-pilot-b/`，不触碰 Pilot A |

## 检索器（P1）

- LLM 只生成 **2–3 个核心词**；逐词检索后按 `max` 合并，避免长查询稀释。
- 字段权重 `name:4.0 / desc:2.0`，在 **EXP-003 的 27 条开发集**上扫描选出（不使用本预实验的 4 条任务）。
- 旧检索器保留为 `legacy_retrieval.py`，仅供离线诊断。
- 配置冻结在 `retrieval_config.json`，运行摘要中记录其内容。

## DDP（P2）

四种决策：`select` / `search` / `expand` / `abstain`。初始证据含 id、名称、角色、模块、子节点数；
search 与 expand 只做只读获取；历史证据留在会话中（重复上下文按真实 Token 计费）。
重复检索、重复展开、未观察 id、循环决策都会被识别。

## 三组（P3）

| 组 | 检索 | 初始候选 | 决策上限 | 额外获取 |
|---|---|---|---|---|
| B0 | v2 | Top-5 | 1 | 0 |
| B1 | v2 | Top-15 | 1 | 0 |
| B2 | v2 | Top-5 | 3 | 2 |

改写每条任务只做一次，三组共享；组执行顺序按任务轮换。无专家内存、无持久记忆。

## 运行

```bash
python3 -B experiment.py dry-run --config config.example.json --output <new-dir>
python3 -B experiment.py mock    --config config.example.json --output <new-dir>
python3 -B experiment.py live --config <outside-repo.json> --output <new-dir> \
  --live --confirm-live --approve-endpoint https://api.deepseek.com/chat/completions
python3 -B -m unittest tests.test_experiment -v
python3 -B scripts/weight_scan.py      # 权重扫描（开发集，可复现）
python3 -B scripts/aggregate.py <run-dir>   # 按组汇总 token/缓存/延迟
```

预算：24 次调用上限、0 重试、单次输出 ≤64、总输出 ≤1536、估算上限 ¥5。
