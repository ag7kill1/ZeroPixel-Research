# ZeroPixel-Research · Public Research v0.1 RC2

通用桌面智能体至少需要看见哪些状态，才能完成可独立验证的任务？本研究只允许授权的无障碍接口、窗口元数据、结构化接口和文本。禁止截图、OCR、视觉模型和应用专用操作脚本。

从[研究架构与待验证假设](RESEARCH.md)进入，按[实验索引](experiments/RESULTS.md)检查原始数字、失败和勘误。建议先读 [004A 独立审计](research/audits/ZP-EXP-004A-PILOTS.md)和[方向勘误](research/uef-acceptance/ERRATA.md)，再评估模型表现。

Kate 单快照的语义表示将 209,634 B 降至 94,545 B，保留 377 个命名动作槽，24 道可回答静态题中有 22 道保留完整证据。004B 全树和按需组分别选对 10/10 和 9/10 个正例入口。入口选择无法证明实际操作成功，小样本也不足以证明成本优势。

## 无历史离线复核

解压后进入 ZeroPixel-Research，使用 Python 3.11+ 标准库。无需 Git、桌面会话、模型、网络或密钥。仅执行以下入口。历史报告中的 checkout、在线调用和桌面采集命令仅供考察当时的方法。

```sh
python3 -B experiments/check_baseline.py
```

入口在临时目录运行九套测试、历史核算、模拟调用、独立评分与预算回放。四套旧预实验使用固定测试时钟。若只复核 004A，进入 research/llm-interface 后执行 `python3 -B -m uef.history review.json`，输出必须是新文件。预期 96 个单元、153 次请求、106043 Token。

- 三轮 Pilot 直接读取包内输入，按 verification/history.json 逐文件校验 SHA-256。003B 旧评估器来自 experiments/pre_fix，只在临时副本替换。新 UEF 清单不记录仓库 HEAD，源码摘要会改变。旧清单不能当作当前代码生成的清单使用。
- SHA 和 PR 编号仅为溯源标签。包内无历史对象，无法验证提交链或恢复脱敏前字节。001 部分环境、窗口和探测日志已移除，旧报告仍会提及它们。002 系列比较排除环境、计时和源摘要。003 检索表 108 行中 bytes、cum_bytes 各 27 处，top1_score 69 处与归档不同，已知差异由入口检查。
- 离线复核不能重演历史服务响应、实扣费用或桌面状态。EXP-005 未纳入。许可证待定，本候选包等待负责人授权。


**内部候选，未授权发布。** 见[权利边界及脱敏说明](RIGHTS.md)。
