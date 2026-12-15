# 勘误：独立核算脚本（对照 PR #15 原始验收）

- 日期：2026-12-13
- 范围：只修正 `research/uef-acceptance/verify.py` 与新增离线测试
- 原始记录：PR #15 的 `REPORT.md`、`verify.py`、`sensitivity.json` **保持不变**

## 旧脚本的问题

| # | 问题 | 旧行为 | 新行为 |
|---|---|---|---|
| 1 | 用原始 JSONL 文件字节哈希代替对象摘要 | `sha256(events.jsonl)`，必然与 seal 不符 | 独立实现 UEF 规范化 JSON（sorted keys、compact UTF-8、no NaN、数组保序），再对**事件对象**取 SHA-256 |
| 2 | 缺失 Usage 按零处理 | `e.get(x) or 0` 把 null 变成 0 | 保留 null，分开报告 known_subtotal 与 complete；缺失不参与求和 |
| 3 | 费用只按 prompt 总量计 | 忽略缓存命中/未命中差异 | 按 cache hit / miss / output 分别计费 |
| 4 | 缓存用量不一致无处理 | 直接采用 | 按公共预算器的保守规则按**全 miss** 计费，并在 notes 中报告异常 |
| 5 | 负例只看 `chosen is None` | 非法输出、API 错误、未运行都可能被算作正确拒绝 | 只有 `outcome == "abstain"` 才算正确拒绝 |
| 6 | 分母用实际行数 | 只统计已运行单元 | 用清单 `spec.units` 的全计划分母，区分 not_run |
| 7 | 不校验调用配对与事件摘要 | 无 | 校验 attempt_started/finished 配对、seal、share、score 的摘要一致性 |
| 8 | 不一致也返回 0 | 总是 0 | 任何不一致 `FAIL` 并返回 1 |

## 影响

- PR #15 报告中的"seal/share 摘要不符"是**旧脚本口径错误**，不是 UEF 缺陷；UEF 的摘要是正确的（对象摘要）。
- PR #15 报告 §4 已用 `uef.common.digest` 手工复核并得出"一致"，结论不变；本次把该方法固化进脚本并加测试。
- 旧脚本在 mock 运行上的费用（0.0010560）恰好与框架一致，因为该夹具无缓存命中；有缓存时旧脚本会算错。

## 测试

`tests/test_verify.py`：7 项，覆盖对象摘要 vs 文件字节、null Usage、缓存异常、非法输出不计拒答、配对、断尾、分母不一致。全部通过。
