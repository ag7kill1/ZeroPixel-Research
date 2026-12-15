# ZeroPixel · ZP-EXP-001

**Linux 桌面应用的非像素信息源调查**——在不使用截图、OCR、视觉语言模型的前提下，评估一个 GUI Agent 能从系统与应用程序中拿到哪些结构化信息。

研究对象：**Kate 26.08.3**（KDE 文本编辑器）
环境：Arch Linux · KDE Plasma 6.8.2 · KWin 6.8.2 · Qt 6.12.0 · **Wayland**（含 XWayland `:1`）· 虚拟化 虚拟机

---

## 一句话结论

在 Wayland 会话中，**不依赖像素**即可获取"窗口—控件树—文本—菜单—对话框—焦点"的绝大部分信息：

- **AT-SPI** 是感知主力（窗口、层级、角色、名称、正文文本、光标、动作、状态、几何、当前活动窗口）
- **D-Bus** 补充"动作可用性"（62 个动作对象、快捷键、启用状态）
- **文件系统**确认"落盘结果"（唯一能验证保存内容与路径的源）

**唯一确认拿不到的是窗口叠放顺序（z-order）**——它只存在于合成器内部。

---

## 关键实测数据

| 指标 | 数值 |
|---|---|
| AT-SPI 树规模 | 608 节点（欢迎页）→ 996（新文档）→ 1131（另存为对话框） |
| 接口覆盖 | `Action` 602/608、`Text` **8/608**、`Value` 4/608 |
| D-Bus 动作对象 | 62（48 enabled、23 带快捷键） |
| 窗口 / X11 客户端 | 10 个 frame / **1** 个 XWayland 客户端 |
| 正文可读性 | 19 字符、`caret_offset=19`、字符包围盒 `(121,126,6,0)` |
| 保存后后端信号 | 6 个动作由 disabled → enabled |
| Wayland 全局对象 | 66 个，**0 个** foreign-toplevel 协议 |

---

## 仓库结构

```
.
├── 00-ZP-EXP-001-总报告.md      # 合并版总报告（推荐从这里读）
├── report/                      # 六份分实验报告 A–F
├── scripts/                     # 全部采集脚本（可复现）
├── logs/                        # 原始命令输出与快照 JSON
├── artifacts/                   # 产物：保存的测试文件、编译的探针
└── README.md
```

| 实验 | 内容 |
|---|---|
| A | 环境调查：内核、Plasma、Qt、Wayland、AT-SPI、Kate、工具链 |
| B | AT-SPI：608 节点树、角色/接口分布、文本与几何覆盖、焦点异常 |
| C | D-Bus：69 对象、18 接口、62 动作、3 信号 |
| D | 窗口与系统信息：窗口清单、焦点、几何、X11 vs Wayland 边界 |
| E | 动态状态：7 步人工操作的逐步差分与覆盖矩阵 |
| F | 高级源预调查：Meta-Object / GammaRay / QPainter / HarfBuzz / QSG |

---

## 快速开始

```bash
# 1) 环境采集（只读）
bash scripts/expA_env.sh

# 2) 开启无障碍（可逆的运行时设置）
dbus-send --session --print-reply --dest=org.a11y.Bus /org/a11y/bus \
  org.freedesktop.DBus.Properties.Set \
  string:org.a11y.Status string:IsEnabled variant:boolean:true

# 3) 启动 Kate（若使用官方包本地解包，先 source 前缀环境）
source scripts/env_kate.sh && kate &

# 4) 采集
python3 scripts/atspi_dump.py --app kate --json logs/B_kate_tree.json
python3 scripts/dbus_actions.py org.kde.kate-2 logs/C_actions.json
python3 scripts/snapshot.py --label 00_baseline
```

> `dist/`（安装包）与 `opt/`（解包后的 Kate）被 `.gitignore` 排除，不随仓库分发。

---

## 约束与合规

1. 全程未截图、未读像素、未使用 OCR
2. 未接入任何 LLM API
3. 未修改系统核心组件（Kate 以官方签名包本地解包运行，包数据库零改动）
4. 未做进程注入、内存读取或提权（`sudo` 被沙箱 `no_new_privs` 拒绝后改用免 root 方案）
5. 仅使用新建测试文档，未读取私人文件
6. 所有结论均标注 `[实测]` / `[推断]` / `[猜想]`，并附原始输出
