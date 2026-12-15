# UEF-Live-Smoke-001 — 真实联调报告（P3）

- 执行时间：2026-12-13T13:44:17Z（Asia/Shanghai 21:44）
- 基线：PR #16 / `b712373c147c98943fadd3a1137b21c280bd91a5`
- 环境：Arch Linux / Python 3.14.10
- 授权：项目负责人明确授权 P3；**仅一次真实调用，未重试**
- 端点：`https://api.deepseek.com/chat/completions`
- 模型：`deepseek-flash`，thinking 关闭，输出上限 32

---

## 1. 执行前检查

| 项 | 结果 |
|---|---|
| 官方报价复核 | 2026-12-13 重新抓取，`deepseek-flash` 1M 上下文、峰值 $0.30/$1.20/$0.006，未变 |
| 报价窗口 | 冻结窗口 2026-12-13T00:00Z ~ 2026-12-14T00:00Z，执行时在窗口内 |
| 保守预留 | `1,000,000 × 2.40/1e6 + 32 × 9.60/1e6` = **¥2.4003072 ≤ ¥3.00** |
| 授权标志 | `--live --confirm-price --approve-endpoint <精确 URL>` 齐备 |
| 密钥 | 仅从环境变量读取，未打印、未写入、未提交 |
| 调用上限 | `max_calls=1`、`max_retries=0`、输出 ≤32 |

---

## 2. 实际调用结果

| 项 | 值 |
|---|---|
| HTTP 状态 | **200** |
| 实际返回模型 | **`deepseek-flash`**（与请求一致） |
| finish_reason | **`stop`** |
| 协议决策 | `select`，选择 **`n1`**（唯一可接受入口） |
| 评分 | `complete=true`，`correct_selection=1` |
| 输入 / 输出 / 总计 | **233 / 10 / 243** Token |
| 缓存命中 / 未命中 | 0 / 233 |
| reasoning tokens | 未报告（保持 null） |
| 请求 / 响应字节 | 1061 / 493 |
| 供应商往返 / 端到端 / 本地 | **674.42 ms / 691.745 ms / 17.325 ms** |
| run_id | `f0a5627b0b104b929ec8c7265ab2215e` |
| 请求指纹 | system_fingerprint `bc19ba97…`，response_id `91ddd5ca…` |

---

## 3. 费用与账本

| 项 | 值 |
|---|---|
| 框架估算费用 | **¥0.0006552** |
| 独立重算 | `233 × 2.40e-6 + 10 × 9.60e-6` = **¥0.0006552**（完全一致） |
| 预留 → 结算 | 2.4003072 → 0.0006552 |
| 未结预留 | **0** |
| 未知费用 | false |
| 停机 | 无 |
| seal | `count=10`，`events=2dbd4667…` |
| 账本闭合 | `score.ledger == share.ledger == digest(完整事件)` ✅ |

独立审计器（`research/uef-acceptance/verify.py`）结果：`checks_failed=0`、`settled_cny=0.000655200`、`correct_selection=1`、退出码 0。

---

## 4. 脱敏导出检查

`share.json` 仅包含 `complete/currency/error/events/events_sha256/finished/ledger/manifest/mode/planned/usage/version`：

- 无 prompt、无模型原文、无密钥、无请求头；
- 合成节点名（`文件`/`保存`）未出现；
- `events_sha256 = ffff376f…` 与公开投影一致；
- `ledger = 2dbd4667…` 与完整账本一致。

---

## 5. 偏差与说明

1. **高峰/非高峰**：执行时间 13:44 UTC 属非高峰，官方价实际为峰值的一半；冻结清单仍按**峰值**预留与计费，属保守上界，实际扣费应不高于估算。
2. 估算基于 provider 报告的 usage，未查询供应商账单接口；「未结预留为 0」指软件侧账本闭合。
3. `model_version`、`request_id` 未报告（null），按要求保留未知，不推测。
4. thinking 以 `{"type":"disabled"}` 发送并被接受。

---

## 6. 结论

基础设施联调成功：一次真实调用完成合法 `select`，HTTP 200、模型一致、`finish_reason=stop`，费用可独立复算且与框架完全一致，账本闭合、未结预留为零，导出通过脱敏检查。

**未发起第二次调用**；未合并 main；未启动 EXP-005；未执行 GUI 操作。

---

## 7. 证据

- `evidence/live-run.log` — 运行输出
- `evidence/live-audit.log` — 独立审计输出
- `evidence/score.json` — 评分（无提示/响应）
- `evidence/share.json` — 脱敏导出
