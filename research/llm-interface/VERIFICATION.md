# LLM 接口工程验证

基线为 Draft PR #6 的 a1a1a9dfd401a3f96814981a3cd5a8b737ab435a。Windows 11 build 26300、Python 3.12.16，2026-12-11。验证只使用显式合成文本与 mock transport。 基线草稿 PR · [复现命令](README.md#依赖和离线复现)

| 检查 | Windows 结果 |
| --- | --- |
| 接口单元和模拟协议 | 19 项通过。覆盖请求序列化、usage 缺失、缓存与 reasoning、HTTP 错误、超时、预算、重试、隐私、隔离和真值分离 |
| EXP-003B 回归 | 12 项通过，其中包含冻结快照的结构重建断言 |
| CLI dry-run | dry_run，0 次传输。测试确认未读取 DEEPSEEK_API_KEY |
| CLI 模拟 smoke | protocol_passed，1 次模拟传输。10/3/13 是测试夹具的输入、输出、总 Token 计数 |
| Arch 联调 | 本提交尚未在 Arch 执行。真实 smoke 命令见 README，用户提供的先前连通结果属于独立验证 |

首次测试里的时间预算用例在上一次预留未结算时就申请第二次，命中并发保护。用例改为先结算，再验证总时限；最终回归全部通过。 [测试代码](tests/test_interface.py) · [模拟数据](examples/mock-output/)

## 工程修正与理由

| 设计点 | 实现和理由 |
| --- | --- |
| 保守预留 | 用所确认的输入上界和输出上限预留。用量指标只取供应商字段，避免字节转换成估计 Token 后混入测量 |
| 计费不明和重试 | 响应缺少可核对的用量、返回模型与报价对象不一致或网络超时，都会停止后续请求。模拟可结算错误用来测试逐尝试重试记账 |
| 真实 smoke 授权 | 启动时独立核对 live、确认标记和具体目标地址，拒绝跳转。调用方等待超时后，预留仍处于未结算状态，因为远端可能继续处理 |
| 日志原样字段 | 用量树保留安全的数字、布尔和 null 字段。省略自由文本与凭证；请求和响应正文仅允许固定合成样例 |
| 研究状态 | 测试和验证器单独运行。保留旧 adapter stub、既有结果及冻结任务。使用新的输出目录承载接口验证 |

OpenAI Python SDK 的请求标识与重试分类用于对照。此实现的重试绑定 ZeroPixel 的预算与计费判定。DeepSeek 参数映射以官方的 chat/completions 和 thinking 说明为准。 [SDK 请求标识](https://github.com/openai/openai-python/blob/cdf455a50c579c4a5ee279d627a138828e1db2b3/README.md#request-ids) · [DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) · [Thinking 参数](https://api-docs.deepseek.com/guides/thinking_mode/) · [错误码](https://api-docs.deepseek.com/quick_start/error_codes/)

后续真实模型指标和 GUI 任务结果须单独验证。此交付只打开已审阅的单次联调入口。
