# v0.1 离线验收

2026-12-13 · Windows 11 build 26300 · CPython 3.12.16 x64 · 仅 Python 标准库、Git、内存传输与临时目录。未使用真实凭据，未访问模型服务。测试入口位于 research/llm-interface，详见[复现命令](../README.md)。

```text
python -B -X utf8 -m unittest discover -s tests -v
Ran 38 tests in 6.610s
OK
```

19 项原接口测试与 [19 项框架测试](../tests/test_uef.py) 通过。以下为可断言的结果，合成响应中的 Token 和费用仅用于验算。

| 检查 | 观测 |
|---|---|
| 本地 Git 仅取固定 blob | 与 [history.json](history.json) 逐字段一致，96 单元与 153 次调用通过，缺历史用量会报错 |
| 三模式对照 | dry-run、mock、标记 live 的内存传输共用同一组响应，每条轨迹 5 个请求 SHA-256 逐次相同。消息数 2、4、2、4、2。各离线运行记录 5 次 attempt_finished，合成 Token 合计 260 |
| 正常取证 | 初始命中 0，展开和检索后命中 2，另有正确放弃 1。一次容器拒绝后展开再选择共 3 步 |
| 共享依赖 | 两组共享改写共 3 笔，独立运行口径每组 2 笔。恢复后改写没有重发 |
| 非法输出 | 非数组查询、选择未见对象、非 JSON 分别生成 bad_query_shape、unobserved_id、invalid_action。重复检索与重复展开拒绝 |
| 限额 | dry-run 限 1 次，1 个中断、2 个未运行，保留 3 个计划分母。最后一笔合成输出超限，5 笔均记录但仅完成 2 个单元，状态 incomplete |
| 无 Usage | 第一笔即停止，Token 空值、整轮费用未知、未结预留大于零。已过期的价格窗口在模拟 live 发送前拒绝 |
| 中断 | KeyboardInterrupt 封存部分结果。第 3 次请求开始后日志截断，恢复 1 个完成、1 个中断和 1 个未运行，保留预留且禁止续跑。完整单元边界恢复只新发 3 笔，5 笔累计账与无中断一致 |
| 隔离与导出 | 未授权初始项、错误清单/源码/响应/真值哈希、被追加的已封存日志均拒绝。脱敏投影无测试私有标记，聚合值和账本摘要匹配 |
| 可移植性 | CRLF 清单与 LF 版本匹配，键顺序无关，单元顺序有影响。Arch Linux 实机未测 |

另外执行 CLI freeze、run、score 和 export，两种离线模式均为 3/3 个单元，2 次 select 与 1 次 abstain。运行与评分只验证静态证据、协议和记账，未执行 GUI，未验证模型成功率。
