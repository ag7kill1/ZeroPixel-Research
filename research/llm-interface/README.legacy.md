# ZeroPixel LLM 实验接口

基于 EXP-003B 的 a1a1a9d 实现纯文本 dry-run 和单次 smoke。运行器把摘要写成 JSON，把运行、任务及每次尝试写成 JSONL。测试数据和独立验证器放在观察与模型请求之外。 [接口验证](VERIFICATION.md)

## 依赖和离线复现

Python 3.10 或更新版本，仅使用标准库。以下命令从仓库根目录运行，输出目录需要尚未创建。在 Arch 将 python 换为 python3。

~~~sh
python -B -m unittest discover -s research/llm-interface/tests -v
python -B research/zp-exp-003b/tests/test_corrected.py
python -B research/llm-interface/run.py dry-run --output llm-dry-run
python -B research/llm-interface/run.py smoke --output llm-mock-smoke
~~~

dry-run 校验配置并计算请求字节。默认 smoke 使用内存中的模拟传输并通过独立的固定文本协议校验器。 [脱敏 mock 事件](examples/mock-output/events.jsonl) · [mock 汇总](examples/mock-output/summary.json)

## Arch 联调

真实 smoke 由用户在 Arch 审阅目标提交及配置后执行。复制 config.example.json 到仓库外，填入已确认的 pricing。模型、HTTPS 基础 URL、thinking、max_tokens、超时和预算都在配置里。启动 live 的进程应由用户提供环境变量 DEEPSEEK_API_KEY。只在获准的 Arch 进程中注入，凭证和真实日志留在实验环境。

| pricing 字段 | 填写口径 |
| --- | --- |
| currency | 三位币种，例如 USD。价格与预算使用同一币种 |
| uncached_input_per_million、output_per_million | 已确认时段内每百万 Token 的保守上界，使用十进制字符串 |
| cache_hit_input_per_million | 可选，明确的命中价格。省略时按未命中率计价 |
| input_token_ceiling | 已确认模型可接收的输入 Token 上界。预留使用此上界，便于无分词器时保守结算 |
| valid_from_utc、valid_until_utc | 已确认的价格生效区间，使用带 UTC 时区的 ISO 8601 时间 |
| max_estimated_cost | 本地的估算费用上限，使用十进制字符串 |
| platform_budget | 可选，记录用户已在供应商侧设置的同币种预算；本地估算采用两者较小的上限 |

供应商预算由用户在平台上设置（若有该功能）。本机预留按未命中费率和配置的模型输入上界计算，报价要覆盖本次请求窗口。价格配置由用户确认并记录在运行快照里。 [DeepSeek 模型和价格](https://api-docs.deepseek.com/quick_start/pricing)

从仓库根目录执行以下单行。路径参数可以按 Arch 环境更换。此命令只允许一次真实尝试，输出上限为 32。

~~~sh
python3 -B research/llm-interface/run.py smoke --config "$HOME/zeropixel-live.json" --output "$HOME/zeropixel-live-smoke" --live --confirm-live --approve-endpoint https://api.deepseek.com/chat/completions
~~~

确认前可用同一个配置先执行 dry-run，输出到另一个新目录。mock 与 dry-run 都不会读取模型凭证。live 同时核对明确的授权、批准的完整 HTTPS URL 和单次预算，使用系统 TLS 校验。 [DeepSeek Chat Completions 协议](https://api-docs.deepseek.com/api/create-chat-completion/)

## 接口和记录

- ModelAdapter 先用 prepare 序列化逐条纯文本 messages，再用 send 发出已计入预算的字节。DeepSeekAdapter 只向 DeepSeek 后端发送其支持的 thinking。seed 冻结在运行配置中，适配器声明支持时才发送。工具能力当前为关闭。
- SessionManager 每次 start 创建独立会话。调用方显式追加消息和注入有来源、版本的普通或专家记忆。reset 清空消息与记忆并更新会话 ID。供应商缓存由供应商管理。
- BudgetController 对每次尝试检查次数、请求字节、单次与累计输出和剩余时间。遇到未知计费便保留未结算预留并停止。实验接口只在明确启用重试且上一尝试可结算时重试。当前 live smoke 固定为一次尝试。
- UsageRecorder 记录真实返回的 usage 计数、缓存、reasoning、请求和模型标识、HTTP 状态与 timing。reasoning 单列，completion 和 total 保持服务端定义。缺少的值为 null。单独记录本地耗时和费用估算。
- payload_policy 可选 none 或 safe_text。safe_text 仅允许固定的合成 smoke 文本，JSONL 对其他消息保留字节计数与计量字段。敏感字段、任意用量文本、认证头、原始错误正文和 reasoning 正文不进入日志。

后续模型实验可查阅 [adapter.py](llm_experiment/adapter.py)、[session.py](llm_experiment/session.py)、[budget.py](llm_experiment/budget.py) 和 [runner.py](llm_experiment/runner.py)。本轮验证的成功状态是 protocol_passed。GUI 后置状态验证由后续实验独立接入。
