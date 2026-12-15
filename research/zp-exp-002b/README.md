# ZP-EXP-002B Semantic Masking

用 EXP-001 快照和 EXP-002 的参考题做离线语义消融。在原有静态题之外，增加 23 道留出题，比较字段替代、恢复边界与累计字节成本。此分支依赖 EXP-002 提交 a79c54f。 [实验报告](report.md) · 上游草稿 PR #2

## 复现

在仓库根目录运行，使用 Python 3.10 或更新版本及标准库。

~~~sh
python -B -m unittest discover -s research/zp-exp-002b/tests -v
python -B -m unittest discover -s research/zp-exp-002/tests -v
python -B research/zp-exp-002b/scripts/run.py
~~~

可用 --source 指定 EXP-001 日志目录，用 --output 指定单独的结果目录。默认输入为 research/zp-exp-001/logs，输出为本实验的 results。汇总包含输入哈希及随机种子。 [汇总](results/summary.json)

| 路径 | 内容 |
| --- | --- |
| [scripts/masking.py](scripts/masking.py) | 五种遮盖配置、显式与静默输出、单次最多查 48 个快照引用的恢复接口 |
| [scripts/run.py](scripts/run.py) | 消融、确定性证据判定、成本对照和结果导出 |
| [benchmarks/questions.json](benchmarks/questions.json) | 留出题和检索词 |
| [benchmarks/reference.json](benchmarks/reference.json) | 独立参考证据、允许的替代证据与原始缺失字段 |
| [results/ablation.jsonl](results/ablation.jsonl) | 每个遮盖配置、种子、缺失原因和输出条件的完整题数、证据比例及逐题状态 |
| [results/costs.jsonl](results/costs.jsonl) | 每题每种策略的请求、响应、累计字节和证据状态 |
| [results/failures.jsonl](results/failures.jsonl) | 留出集在扩查与回退后的失败记录 |
| [tests/test_masking.py](tests/test_masking.py) | 来源缺失、遮盖、策略边界、成本和文本接口测试 |

## 纯文本模型接口

scripts/text_model.py 中的 run_trial 接收题目文本、已经配置权限的 Session，以及调用方明确提供的模型适配器。适配器接收文本消息，回传 Reply，可附实际输入 Token、输出 Token 和延迟。会话记录作答、置信度、信息不足和查询请求。后续可独立标注正确率、信息缺失时的错误自信率、必要查询召回率、不必要查询率和恢复后的正确率，按真实回传汇总 Token、调用次数和延迟。调用方负责选择获准的本地模型与隔离环境。实验主程序只运行确定性检查，模型结果字段为未运行。 [接口](scripts/text_model.py)
