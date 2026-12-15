# ZP-UEF-Live-Smoke-001 — 离线准备报告

- 日期：2026-12-13（Asia/Shanghai）
- 基线：PR #15 / `b1f1f847424f10daeb0a2e5946079072824a966b`
- UEF：`3f347551194bbdb91fb218cf3038fc14cbd92e72`（PR #14）
- 历史数据：EXP-004B `ecef7132f9767852abe4c7add159c64b23d2429f`（PR #13）
- 环境：Arch Linux / Python 3.14.10
- **本报告只覆盖 P0–P2 离线准备；未发起任何付费 API 调用。**

---

## P0 预算分析与历史回放

### 规则核对

`BudgetController.reserve()` 在每次发送前检查：

```
settled_total + reservation(ceiling, max_tokens) <= cap
```

`settle()` 只把**本次实际费用**累加进 `settled_total`。**不是**把每次预留都当作已消费。
三种口径必须区分：

1. **整轮最坏成本**：`calls × reservation`（上界，不代表实际）；
2. **实际历史用量回放**：按顺序结算每笔；
3. **单笔预留**：一次调用发送前的检查值。

### 63 条历史调用回放（[replay.py](replay.py)，[replay_summary.json](replay_summary.json)）

使用 EXP-004B 的原报价（2.40 / 9.60 / 0.048 CNY 每百万，cap ¥5），固定历史时钟在其有效窗口内；**仅作历史分析，不作为新 live 报价**。共享改写、缓存、输出与已结算费用口径全部保留。

| 场景 | ceiling | 预留/次 | 回放结果 | 停机位置 |
|---|---|---|---|---|
| 配置上界 | 200,000 | ¥0.4806 | 63/63 通过，结算 **¥1.262820576** | 无 |
| 模型上下文上界 | 1,000,000 | ¥2.4006 | 63/63 通过 | 无 |
| 反事实：观测最大 prompt | 42,123 | ¥0.1017 | 63/63 通过 | 无 |

**对照**：若错误地把每次预留累加，200k 口径为 **¥30.28**、1M 口径为 **¥151.24**，都会"超预算"——这正是需要纠正的读法。

结论：该历史轨迹在三种口径下都能通过预算；**这不保证未来轨迹也能通过**。没有可靠依据支持更紧的上界，因此**不启用**更紧上界，也未改动预算器。

---

## P1 独立核算脚本修正

`verify.py` 重写为独立审计器（不 import `uef`，自行实现规范化 JSON 哈希），新增 `tests/test_verify.py`（7 项，全通过）：

- 对象摘要：manifest / 完整事件账本 / 公开投影，分别校验；不再用文件字节哈希；
- 缺失 Usage 保留 `null`，区分已知小计与完整总额，缺失不当零；
- 按 cache hit / miss / output 分别计费；不一致的缓存用量按**全 miss** 保守计费并报告异常；
- 只有合法 `abstain` 算负例正确拒绝；非法输出、API 错误、未运行、预算中断都不算；
- 全计划分母、调用配对、事件摘要、评分一致性；不一致时退出码 1。

差异说明见 [ERRATA.md](../uef-acceptance/ERRATA.md)，PR #15 原始记录未改。

---

## P2 最小真实联调入口（离线）

[smoke.py](smoke.py) 复用 UEF 的 `ExperimentManifest`、`DecisionEngine`、`HTTPS Transport`、`BudgetController`、`EventLedger`、`IndependentEvaluator`，没有第二套调用或计费链。

- 一个**完全合成**任务、3 个合成节点（文件/保存/帮助），不含真实桌面、文档、路径或用户资料；
- 无 GUI 动作、无专家内存、无持久记忆、无 CLP、无额外检索；
- 模型 `deepseek-flash`、thinking 关闭、**最多 1 次调用**、输出 ≤32、**禁止重试**；
- 默认离线；live 需要 `--live --confirm-price --approve-endpoint <精确 URL>` 且环境中有 `DEEPSEEK_API_KEY`（不打印、不写入、不提交）。

### 离线结果

```
{"model": "deepseek-flash", "endpoint": "https://api.deepseek.com/chat/completions",
 "max_calls": 1, "max_tokens": 32, "reservation_cny": 2.400307, "cap_cny": "3.00", "fits": true}
offline run_ok score True
```

- 冻结 → mock → score → export 全部通过；合法 `select`，`score.complete = true`；
- 独立审计：`checks_failed = 0`，结算 **¥0.0003648**；
- 账本闭合，`share.json` 仅含白名单字段。

### 预算预检

确认后的最坏单笔预留 = `1,000,000 × 2.40/1e6 + 32 × 9.60/1e6` = **¥2.400307 ≤ ¥3.00**，预检通过。
软件估算限额不等于供应商硬性扣款上限。

### live 闸门（未授权，未调用）

```
$ python3 -B smoke.py --output ... --live
STOP: live requires --confirm-price and the exact approved endpoint   (rc=2)
```

未设置授权标志时，脚本在建立 transport 之前退出，不读取密钥、不联网。

### 报价核验（2026-12-13）

官方页面：`deepseek-flash` = DeepSeek-V4.1-Flash-1017，上下文 **1M**，最大输出 384K；
峰值 $0.30（miss）/ $0.006（hit）/ $1.20（输出）每百万，非峰值减半。
按 1 USD = 8.00 CNY 的保守上界换算为 2.40 / 0.048 / 9.60，冻结清单记录来源与窗口（2026-12-13 ~ 2026-12-14）。

---

## 未验证项与失败

| 项 | 状态 |
|---|---|
| 真实 API 调用 | **未执行**（未授权） |
| 供应商实际返回模型 / finish_reason / HTTP 状态 | 未验证 |
| 端点可达性、密钥有效性 | 未验证 |
| 真实 usage 与估算费用一致性 | 未验证 |
| 真实输出的合法性（是否 select/abstain） | 未验证 |
| 真实调用后的未知费用停机 | 未验证 |

本轮无失败用例；live 闸门与预算预检按设计拒绝。

---

## 等待授权（P3）

授权后执行：一次真实决策 → 记录 provider usage、实际模型、finish reason、HTTP 状态、请求摘要、延迟、估算费用与未结预留 → 独立评分 + 脱敏导出 → 报告账本闭合。
任何未知费用、超预留、超时、模型不匹配都停止并报告，不自动重发。

## 复现

```bash
cd research/uef-live-smoke
python3 -B replay.py
python3 -B -m unittest ../uef-acceptance/tests/test_verify.py -v
python3 -B smoke.py --output <new-dir>
```
