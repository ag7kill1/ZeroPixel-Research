# ZP-EXP-002 最小充分 GUI 信息实验

用 EXP-001 的静态 Kate 树对比六种非像素表示。逐题检查能否从表示中取回预先写定的参考证据，并单独审计七份动态快照。完整方法、结果和失败样例见[实验报告](report.md)。

## 复现

在仓库根目录使用 Python 3.10 或更新版本。脚本只读取本地 EXP-001 数据，依赖 Python 标准库。

~~~sh
python -B -m unittest discover -s research/zp-exp-002/tests -v
python -B research/zp-exp-002/scripts/measure.py --source research/zp-exp-001/logs --output research/zp-exp-002/results --repeats 7
~~~

在 Arch Linux 上可用 python3。默认输出路径与上述命令相同。复跑会更新耗时分布。需要检查完整的序列化表示时，可用 --emit-views 指定仓库外的本地目录。该导出含源字段，可能含本地路径与环境文本，应留在本机。分支中的结果文件只记录统计、证据位置与匹配状态。

| 路径 | 内容 |
| --- | --- |
| [representations/views.py](representations/views.py) | Raw、Visible、Semantic、Action-Oriented、Fused、Task-Aware 的实现与证据读取 |
| [benchmarks/questions.json](benchmarks/questions.json) | 39 道问题、数据分组与检索词 |
| [benchmarks/reference.json](benchmarks/reference.json) | 独立参考答案、原始证据地址与不可回答的依据 |
| [results/source_stats.json](results/source_stats.json) | 源树分布、字段质量、重复和序列化字节数 |
| [results/comparison.json](results/comparison.json) | 各模式成本、字段和动作槽保留、逐查询数据与融合候选 |
| [results/benchmark.jsonl](results/benchmark.jsonl) | 逐题结果，missing_atoms 指向参考证据数组中的序号，从 1 起算 |
| [results/dynamic.json](results/dynamic.json) | 七份动态快照的摘要覆盖和状态变化 |
| [tests/test_experiment.py](tests/test_experiment.py) | 字段缺失、可见祖先、动作身份、融合不确定性与扩查回归测试 |
