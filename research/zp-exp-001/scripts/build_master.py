#!/usr/bin/env python3
"""Assemble the merged ZP-EXP-001 report (A-F) into a single Markdown file.

- demotes every heading one level so each chapter nests under '## 实验 X'
- rewrites relative links (../logs/x -> logs/x) since the merged file sits at zp-exp-001/
- prepends an overview (numbers, capability matrix, errata, index) and appends appendices
Usage: python3 scripts/build_master.py
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, '00-ZP-EXP-001-总报告.md')

CHAPTERS = [
    'report/01-实验A-环境调查.md',
    'report/02-实验B-无障碍信息.md',
    'report/03-实验C-应用间通信.md',
    'report/04-实验D-窗口与系统信息.md',
    'report/05-实验E-动态状态.md',
    'report/06-实验F-高级信息源预调查.md',
]

FRONT = """# ZeroPixel ZP-EXP-001：Linux 桌面非像素信息源调查报告

> **实验 A–F 合并版** · 2026-12-10 · Arch Linux / KDE Plasma 6.8.2 / 虚拟化 / Kate 26.08.3
>
> 本报告由六份分实验报告合并而成，原文见 [report/](report/) 目录；所有数据来自真实命令输出，原始日志在 [logs/](logs/)。
>
> 标注约定：**[实测]** 有命令输出支撑 · **[推断]** 由实测直接推出 · **[猜想]** 未验证

---

## 0. 总览

### 0.1 一句话结论

在 Wayland 会话里，**不依赖像素、OCR、视觉模型**，可以获取"窗口—控件树—文本—菜单—对话框—焦点"的绝大部分信息：主力通道是 **AT-SPI**，**D-Bus** 补充"动作可用性"，**文件系统**确认"落盘结果"；三者缺一不可。

**唯一确认拿不到的是窗口叠放顺序（z-order）**——它只存在于合成器内部，需要 KWin 脚本接口才能取出，而该接口会向合成器进程内加载并执行 JS，超出本次授权范围。

### 0.2 关键数字

| 指标 | 数值 | 出处 |
|---|---|---|
| 内核 / 发行版 | `7.2.14-arch1-1` / Arch Linux rolling | 实验 A |
| Plasma / KWin / Qt | 6.8.2 / 6.8.2 / 6.12.0 | 实验 A |
| 会话 | Wayland（`wayland-1`）+ XWayland `:1` | 实验 A |
| AT-SPI | `at-spi2-core 2.62.1`，初始 `IsEnabled=false` | 实验 A |
| 开启无障碍后可见应用 | 5 → **19** | 实验 A-8 |
| Kate | 26.08.3（免 root 解包运行），pid **[PID]** | 实验 A-7 |
| AT-SPI 树规模 | 608 → 996（新建）→ 1131（对话框）→ 996（取消）→ 1010（保存） | 实验 B/E |
| 接口覆盖（Kate） | `Action` 602/608、`Text` **8/608**、`Value` 4/608 | 实验 B |
| D-Bus 动作对象 | **62**（48 enabled，23 带快捷键） | 实验 C |
| 窗口数 / X11 客户端 | 10 个 frame / **1** 个 X11 客户端 | 实验 D |
| 文档文本 | 19 字符，`caret_offset=19`，字符包围盒 `(121,126,6,0)` | 实验 E |
| 保存结果 | 文件 **20 字节**（缓冲区 19→20，自动补 `\\n`），6 个动作转 enabled | 实验 E |
| Wayland 全局对象 | 66 个，其中 **0 个** foreign-toplevel 类协议 | 实验 D |
| 高级源 | Meta-Object 跨进程仅 13/19 属性；GammaRay/QPainter/HarfBuzz/QSG 均受限 | 实验 F |

### 0.3 信息源能力总表

| 信息源 | 能拿到 | 拿不到 / 限制 |
|---|---|---|
| **AT-SPI** | 应用名/pid、窗口标题/几何、608 节点层级、角色/名称、正文文本、光标偏移、动作名、状态位、`ACTIVE` 焦点 | z-order；无文档时正文（`WelcomeView` 无 Text）；261/579 节点几何为 0×0；306/608 名称为空；菜单打开期间 `ACTIVE` 消失 |
| **D-Bus** | 62 个动作对象的 text/toolTip/shortcut/enabled/checked、窗口属性、应用标识、`platformName=wayland` | 文档内容（只有 `setCursor` 写入方向）；细粒度事件（仅 2 个业务信号）；`file_save`/`file_save_as` **永不导出** |
| **文件系统** | 落盘字节、路径、时间戳 | 任何屏幕/UI 状态 |
| **X11 / XWayland** | 仅 XWayland 客户端（本机 1 个） | Wayland 原生窗口完全不可见；`_NET_ACTIVE_WINDOW` 指向 KWin 焦点代理，不能判焦点；`_NET_WM_PID` 可能是命名空间内 PID |
| **KWin D-Bus** | 输出名、当前桌面、`supportInformation()` 诊断文本 | 6.8 的 `supportInformation` **已无窗口列表**；`getWindowInfo()` 需窗口 UUID，无公开入口 |
| **systemd / cgroup** | unit 级状态（active/running/TasksCurrent/MemoryCurrent/CPU） | 具体 PID 身份（`cgroup.procs` 读出 `0 0 0`）；`/proc` 被 PID 命名空间隔离 |
| **Qt Meta-Object** | 类名、QML 类型名（经 `accessible-id`）、13/19 个属性（经 D-Bus） | 完整 QObject 树（需 GammaRay 注入）；`icon`/`font`/`menuRole` 等不可序列化属性 |
| **GammaRay** | 理论上最完整（QObject 树、实时属性、信号、QSG） | 未安装；必须进程内注入 → 违反约束 4 |
| **QPainter** | 像素/矢量绘制 | 输出即像素 → 违反约束 1；且沙箱内 EGL 不可用 |
| **HarfBuzz** | 已知文本的字形排布 | 不能独立感知；本机无 CLI 工具 |
| **Qt Scene Graph** | QML 类型名（间接） | 节点树无跨进程入口 |

### 0.4 修订与勘误

合并过程中对早期结论做了如下修正，均已在对应章节留痕，**原报告不做静默改写**：

| 原结论 | 实际结论 | 修正依据 |
|---|---|---|
| B-3：frame 几何 `(0,0,640,480)` 是"过期值" | 过期的是 **AT-SPI 子控件坐标**（菜单项右边界到 730），顶层窗口 640×480 与 Qt `geometry` 一致；父子矛盾仍未定性 | 实验 C 实测 Qt 属性、实验 D 复核 |
| B-3：AT-SPI 中"没有任何节点有 `ACTIVE`" | `ACTIVE` 存在且逐窗口唯一；当时 Kate 不是活动窗口 | 实验 D 实测 Firefox 带 `ACTIVE` |
| B 早期脚本：608/608 节点都有 `Text` 接口 | 实为 **8/608**；原因是误用废弃 GI 桩 `Accessible.get_text()` | 实验 B-1 |
| B 早期脚本：608/608 节点都无 `Action` 接口 | 实为 **602/608**；原因是方法名应为 `get_n_actions()` | 实验 B-1 |
| B-8/C：推测有文档后 `file_save` 会出现 | AT-SPI 菜单里确实出现 `保存(S)`，但 **D-Bus 始终不导出** `file_save` | 实验 E-2 |
| C-8：`file_close_window` 快捷键 `Ctrl+Alt+W` | 正确为 **`Ctrl+Shift+W`**；Qt 修饰位映射错误 | 修正后与 AT-SPI 交叉验证一致 |

### 0.5 章节索引

| 章节 | 独立文件 | 核心内容 |
|---|---|---|
| 实验 A | [01-实验A-环境调查.md](report/01-实验A-环境调查.md) | 内核/Plasma/Qt/Wayland/AT-SPI/Kate/工具链；发现 bwrap 沙箱；解决 Kate 缺失与无障碍开关 |
| 实验 B | [02-实验B-无障碍信息.md](report/02-实验B-无障碍信息.md) | 608 节点树、角色/接口分布、文本与几何覆盖、动作清单、焦点异常 |
| 实验 C | [03-实验C-应用间通信.md](report/03-实验C-应用间通信.md) | D-Bus 69 对象、18 接口、62 动作、3 信号、与 B 的交叉验证 |
| 实验 D | [04-实验D-窗口与系统信息.md](report/04-实验D-窗口与系统信息.md) | 窗口清单/焦点/几何、X11 与 Wayland 能力边界、进程状态 |
| 实验 E | [05-实验E-动态状态.md](report/05-实验E-动态状态.md) | 7 步人工操作的逐步差分、四源覆盖矩阵、瞬态与重复节点坑 |
| 实验 F | [06-实验F-高级信息源预调查.md](report/06-实验F-高级信息源预调查.md) | Meta-Object/GammaRay/QPainter/HarfBuzz/QSG 的可用性与边界 |

---
"""

APPENDIX = """
---

## 附录 A：约束遵守核对

| 约束 | 执行情况 | 证据 |
|---|---|---|
| 1. 禁止截图/读像素/OCR | 全程未截图、未读像素、未调用任何 OCR | 仅用 AT-SPI/D-Bus/文件系统；`spectacle` 存在但从未调用 |
| 2. 不接入 LLM API | 未接入 | 所有分析由本地脚本与命令输出完成 |
| 3. 不修改系统核心组件 | Kate 用官方签名包**本地解包**运行（`opt/kate`），系统包数据库零改动 | 实验 A-7；`sudo` 被沙箱 `no_new_privs` 拒绝后改用免 root 方案 |
| 4. 不注入/不读内存/不提权 | 未 ptrace、未 LD_PRELOAD、未 attach、未提权 | 实验 F 仅做可用性分析，未运行 GammaRay；未调用 `winId()` 之外的窗口方法 |
| 5. 用新建测试文档，不读私人文件 | 测试文档为实验自建；保存与搜索仅限实验目录 | 实验 E；文件搜索限制在 `/home`、`/tmp` 的 `ZeroPixel_2026_Test*` |
| 6. 结论须有真实输出支撑 | 关键结论均标 `[实测]` 并附命令输出 | 每章均有原始日志链接 |
| 7. 一次一项实验 | A → B → C → D → E → F 顺序推进 | 每步完成后单独成文 |

**唯一的环境改动**：把 `org.a11y.Status.IsEnabled` 置为 `true`（运行时用户设置，可随时置回），用于让 Qt 应用向 AT-SPI 注册。该改动属于无障碍开关，不涉及系统组件。

---

## 附录 B：复现步骤

```bash
# 0) 进入工作目录
cd zp-exp-001

# 1) 环境采集（只读）
bash scripts/expA_env.sh

# 2) 取得 Kate（免 root，不改系统）
#    下载官方 extra 仓库包 + 校验 GPG 签名 + 解包到 opt/kate
gpg --no-default-keyring --keyring /etc/pacman.d/gnupg/pubring.gpg \\
    --verify dist/kate-26.08.3-1-x86_64.pkg.tar.zst.sig dist/kate-26.08.3-1-x86_64.pkg.tar.zst
bsdtar -xf dist/kate-26.08.3-1-x86_64.pkg.tar.zst -C opt/kate

# 3) 开启无障碍（可逆）
dbus-send --session --print-reply --dest=org.a11y.Bus /org/a11y/bus \\
  org.freedesktop.DBus.Properties.Set \\
  string:org.a11y.Status string:IsEnabled variant:boolean:true

# 4) 启动 Kate（带解包前缀环境）
source scripts/env_kate.sh && kate &

# 5) AT-SPI 树 dump
python3 scripts/atspi_dump.py --app kate --text-limit 300 --json logs/B_kate_tree.json

# 6) D-Bus 动作快照
python3 scripts/dbus_actions.py org.kde.kate-2 logs/C_actions.json

# 7) 动态状态快照 / 差分
python3 scripts/snapshot.py --label 00_baseline
python3 scripts/snapshot.py --diff logs/E_snap_00_baseline.json logs/E_snap_02_newdoc.json

# 8) Meta-Object 探针（只内省自身，不接触 Kate）
g++ -O0 -fPIC -no-pie -o artifacts/f_metaobject_probe \\
    scripts/f_metaobject_probe.cpp $(pkg-config --cflags --libs Qt6Gui)
./artifacts/f_metaobject_probe
```

---

## 附录 C：产物清单

"""


def demote(text):
    """Demote markdown headings by one level, leaving fenced code blocks untouched."""
    out = []
    fence = False
    for line in text.splitlines():
        if line.strip().startswith('```'):
            fence = not fence
            out.append(line)
            continue
        if not fence:
            m = re.match(r'^(#{1,6})(\s)', line)
            if m:
                hashes = m.group(1)
                line = ('#' * (len(hashes) + 1))[:6] + line[len(hashes):]
        out.append(line)
    return '\n'.join(out)


def fix_links(text):
    return re.sub(r'\]\(\.\./(logs|scripts|artifacts|report)/', r'](\1/', text)


def listing():
    rows = ['| 类型 | 文件 | 行数 | 大小 |', '|---|---|---|---|']
    groups = [('报告', 'report'), ('脚本', 'scripts'), ('日志', 'logs'), ('产物', 'artifacts')]
    for label, d in groups:
        p = os.path.join(ROOT, d)
        if not os.path.isdir(p):
            continue
        for name in sorted(os.listdir(p)):
            fp = os.path.join(p, name)
            if not os.path.isfile(fp):
                continue
            size = os.path.getsize(fp)
            try:
                with open(fp, encoding='utf-8') as fh:
                    n = sum(1 for _ in fh)
                lines = str(n)
            except (UnicodeDecodeError, OSError):
                lines = '—'
            rows.append(f'| {label} | `{d}/{name}` | {lines} | {size:,} B |')
    return '\n'.join(rows)


def main():
    parts = [FRONT]
    for rel in CHAPTERS:
        path = os.path.join(ROOT, rel)
        with open(path, encoding='utf-8') as fh:
            body = fh.read().strip()
        body = fix_links(demote(body))
        parts.append('\n' + body + '\n\n---\n')
    parts.append(APPENDIX)
    parts.append(listing())
    parts.append('\n> 合并脚本：[scripts/build_master.py](scripts/build_master.py)；'
                 '重新生成：`python3 scripts/build_master.py`\n')
    text = '\n'.join(parts)
    with open(OUT, 'w', encoding='utf-8') as fh:
        fh.write(text)
    print(f'wrote {OUT}: {len(text)} chars, {text.count(chr(10)) + 1} lines')


if __name__ == '__main__':
    main()
