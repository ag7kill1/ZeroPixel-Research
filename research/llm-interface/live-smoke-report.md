# LLM 接口 live smoke 联调报告

- 日期：2026-12-11（Asia/Shanghai）
- 目标提交：`5fc59176cc1f4dbaf5f10fbabb3ad3eb20d3acb0`（PR #7，分支 `codex/llm-experiment-interface`）
- 执行环境：Arch Linux / 内核 7.2.14-arch1-1 / Python **3.14.9**
- 性质：**接口联调**，不是研究实验。1 次调用、0 重试、无 GUI、无研究结论

## 1. 范围与边界

本轮只验证"接口能否在真实后端上跑通并如实记录"。因此：

- 只发送固定的合成 smoke 提示（`SMOKE_TASK`），不发送任何任务、真值或私人内容；
- 最多 1 次尝试、输出上限 32 Token、失败不重试；
- 不开展 EXP-003/003B 的模型对照，不声称任何成功率、Token 节省或学习效果。

## 2. 预检（Arch 独立执行）

| 检查 | 结果 |
|---|---|
| 接口单元 + 模拟协议 | **19/19 通过** |
| EXP-003B 回归 | **12/12 通过**（含冻结快照结构重建断言） |
| CLI dry-run（真实配置） | `dry_run`，0 次传输，`request_bytes=166`，未读取凭据 |
| CLI mock smoke | `protocol_passed`，1 次模拟传输 |
| 端点可达性 | `https://api.deepseek.com/chat/completions` 可达；无凭据 401（不计费） |

## 3. 真实调用配置

配置在**仓库外**生成（`zeropixel-live.json`，权限 600 目录内），不在本 PR 中。

| 项 | 取值 |
|---|---|
| model | `deepseek-flash` |
| thinking | **关闭**（请求体 `{"type":"disabled"}`） |
| max_tokens | 32 |
| max_calls / max_retries | 1 / 0 |
| max_input_bytes | 8192（实际 166） |
| 预算币种 / 上限 | CNY / 1.00 |
| 输入上界（预留用） | 8192 Token |
| 价格有效期 | 2026-12-11T00:00Z ~ 2026-12-12T00:00Z |

**报价依据**：DeepSeek 官方 Models & Pricing（2026-12-11 抓取）。`deepseek-flash` = DeepSeek-V4.1-Flash-1017，上下文 1M、最大输出 384K；列表价为 USD/百万 Token，峰值/非峰值两档（峰值：cache hit $0.006、cache miss $0.30、输出 $1.20）。

**换算**：官方以 USD 计价，本配置用 **1 USD = 8.00 CNY** 的偏高上界，并采用**峰值价**换算：

```
cache miss 输入 2.40 CNY/M · cache hit 输入 0.048 CNY/M · 输出 9.60 CNY/M
```

实际执行时段属非峰值，因此该估算为保守高估。

## 4. 真实调用结果

单次调用，HTTP **200**，状态 `protocol_passed`。

| 指标 | 实测值 |
|---|---|
| prompt_tokens | **11** |
| completion_tokens | **3** |
| total_tokens | **14** |
| prompt_cache_hit_tokens | **0** |
| prompt_cache_miss_tokens | **11** |
| reasoning_tokens | `null`（thinking 关闭，服务端未返回） |
| finish_reason | `stop` |
| 本地耗时 | 1.635 ms |
| 端到端耗时 | 1211.249 ms |
| 供应商往返 | 1209.614 ms |
| 请求字节 / 响应字节 | 166 / 468 |
| 估算费用 | **¥0.0000552** |
| 未结算预留 | 0（已结算） |

费用核对：`11 × 2.40/1e6 + 3 × 9.60/1e6 = 0.0000552`，与记录一致。

### `protocol_passed` 的含义

独立校验器只检查两件事：`finish_reason == "stop"`，且返回文本（去空白）等于固定合成串。通过说明**请求/响应/usage 解析链路正确**，不代表模型具备任何任务能力。

## 5. 脱敏核对

- 凭据仅通过进程环境变量注入；执行后 `unset`；未写入任何文件、日志或提交。
- `events.jsonl` / `summary.json` 中 `sk-` 出现次数：**0**；无 Authorization 头、无原始错误正文、无响应正文。
- 事件仅记录：`request_bytes`、`response_bytes`、`http_status`、usage 计数与耗时。
- 本报告不含密钥、账号、私有路径或配置中的敏感字段。

## 6. 结论与未做

**能说的**：该接口在 Arch + Python 3.14.9 上可对 `deepseek-flash` 完成一次受预算约束的真实调用，并如实记录 usage、缓存、延迟与费用；预算预留 ¥0.019968、实际结算 ¥0.0000552，均在 ¥1 上限内。

**不能说的**：任何关于任务成功率、Token 节省、记忆/索引收益、模型学习能力的结论——本轮没有跑这些实验。

**未做**：多次调用/重试、思考模式、工具调用、GUI 后置验证、EXP-003B 的模型对照。

## 7. 复现要点

```bash
# 仓库外配置 + 环境变量注入（不落盘明文）
python3 -B research/llm-interface/run.py dry-run --config <config.json> --output <new-dir>
python3 -B research/llm-interface/run.py smoke   --config <config.json> --output <new-dir> \
  --live --confirm-live --approve-endpoint https://api.deepseek.com/chat/completions
```

真实调用需要用户提供 `DEEPSEEK_API_KEY`，且只应在获准的 Arch 进程中注入。
