# 相关工作

- **agent-desktop** 通过 Windows UIA、macOS AX 和 Linux AT-SPI 获取桌面无障碍树，支持局部查询和绑定快照的控件引用。可作为零像素工程参照，比较同一批任务上的覆盖率和观察负载。[GitHub 仓库](https://github.com/vercel-labs/agent-desktop)
- **Hybrid Computer Use（HCU）** 已结合程序化操作、语义树与视觉通道，支持批量动作和状态差分。ZeroPixel 可复用这些思路，在零像素约束下单独测量语义覆盖和事件唤醒的收益。[项目与论文](https://microsoft.github.io/Hybrid-Computer-Use/) · [GitHub 仓库](https://github.com/microsoft/Hybrid-Computer-Use)
- **UFO²** 在 Windows 上结合 UIA、视觉信息与应用级能力。可参考它的原生控件操作，并把依赖专用接口的案例作为通用操作层的覆盖对照。[论文](https://arxiv.org/abs/2504.14603) · [实现文档](https://github.com/microsoft/UFO/blob/main/documents/docs/ufo2/overview.md)
- **A11y-Compressor** 通过去冗余和重组无障碍树压缩观察，可用于比较整树压缩与任务按需查询。[论文](https://arxiv.org/abs/2605.00551)
- **Windows Agent Arena** 提供可重置任务及基于最终状态的评估。首轮小实验可沿用这一验证方式，后续再选取任务扩展。[GitHub 仓库](https://github.com/microsoft/WindowsAgentArena)
- **Windows UI Automation** 公开了控件模式和事件 API。不同提供方可能省略部分变化事件，实验需要超时处理和重新查询。[UIA 概览](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview) · [事件订阅](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-eventsforclients)

初步研究问题是，在已知可用的语义接口之上，能否用可复现的覆盖率与失败样例定位缺失信号，并不断降低完成同一任务所需的观察与推理开销。原创性待进一步文献对照与实验检验。
