# ZeroPixel Unified Experiment Framework v0.1

纯文本、单进程、Python 3.11+ 标准库。支持固定非像素快照和只读取证。命令行只提供历史核算、合成响应和离线评分，运行新框架不需要凭据。旧的 run.py 是从 5fc5917 复用的独立 smoke 入口，不在下述流程中。

[独立勘误](ERRATA.md) · [架构与迁移](ARCHITECTURE.md) · [验收记录](verification/TESTS.md) · [复核结果](verification/history.json)

## 历史复核

公开版读取相邻 Pilot 文件并校验 SHA-256。见[复核说明](../../README.md)。


```sh
cd research/llm-interface
python3 -B -m uef.history history-check.json
python3 -B -m unittest discover -s tests -v
```

预期 96 个决策单元、153 笔调用、106043 Token。结果文件按新建模式写入，复跑换一个新名字。测试按解析后的 JSON 与 verification/history.json 全量比较。若 归档输入缺失、未报告用量、计费不平或原始判分不符，复核失败，不能降级成零。

## 从冻结到评分

继续在本目录执行，使用新的私有输出目录。以下命令可在 Arch Linux shell 与 PowerShell 执行。

```sh
mkdir local-runs
python3 -B -m uef freeze fixtures/spec.json fixtures/truth.json fixtures/responses.json local-runs/plan.json
python3 -B -m uef run dry-run local-runs/plan.json fixtures/responses.json local-runs/dry
python3 -B -m uef run mock local-runs/plan.json fixtures/responses.json local-runs/mock
python3 -B -m uef score local-runs/plan.json local-runs/mock fixtures/truth.json local-runs/score.json
python3 -B -m uef export local-runs/plan.json local-runs/mock local-runs/share.json
```

三个合成单元依次验证展开后选择、检索后选择、正确放弃。两种离线模式都经过五次模拟传输和记录，使用夹具中的合成 usage 和已过期的示例价格。不得当作真实调用量、余额或模型能力。dry-run 检查指定轨迹，不保证其他决策也能装入预算。

- **freeze** 由实验准备者把快照、任务、协议、参数和计划顺序固定在清单内，真值和响应只留摘要。seed 是顺序来源声明，执行的是显式 units 顺序，不再洗牌。模型采样种子另看 options.seed、适配器支持和实际发送参数。
- **run** 不接收评分文件。每次使用新目录，写入私有 events.jsonl、summary.json 和 seal.json。输入哈希、响应或代码不符即拒绝。未完成或预算停机返回非零，非法决策等已知终局仍算已执行。
- **score** 只读封存事件与相同真值，输出完整计划行、命中、正确拒答、取证、错误、费用及可用覆盖。返回非零的部分报告仍可读。GUI 验证字段留空。
- **export** 输出按本次运行代号关联的事件和汇总，保留摘要及可复算数值。只发布审核过的 share 文件。清单、原始事件、score 和原始输出目录都按私有数据处理。

## 中断

先确认写入进程已停止。正常捕获的中断会封存为 incomplete，可直接 score。进程被强制终止且没有 seal 时，用下列第一条命令只读复核。只有在最后一条完整事件恰为已结算 unit_finished、仍有剩余计划且原目录未封存时，才可执行第二条离线续跑命令。

```sh
python3 -B -m uef score local-runs/plan.json local-runs/mock fixtures/truth.json local-runs/partial.json --recover
python3 -B -m uef run mock local-runs/plan.json fixtures/responses.json local-runs/continued --resume local-runs/mock
```

续跑保留旧目录，在新目录延续同一 run_id，恢复已用调用、输出、估算费用、执行耗时和共享改写。停机时间不计。尾部破损只允许从完整行生成部分报告，不能续跑。已开始但不知结果的请求保留预留，禁止自动重复真实请求。不要把父目录和续跑目录合计两次。
