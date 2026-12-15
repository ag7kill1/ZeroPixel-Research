#!/usr/bin/env python3
"""ZP-EXP-004B: author 12 NEW tasks against the fresh snapshot and freeze them.

Positives are resolved mechanically: any node whose normalised name equals the task
label is acceptable. Negatives must have zero matching nodes. No truth is used to
build retrieval candidates; the retriever runs naturally at execution time.
"""
import hashlib
import json
from pathlib import Path

from retriever_v2 import norm

HERE = Path(__file__).resolve().parent
SNAP = HERE / "logs" / "tree_frozen.json"
UP = HERE.parent / "zp-exp-003"

# 10 new positives (labels absent from the 27-query dev set) + 2 negatives.
TASKS = [
    ("N01", "打开一个新的主窗口", "新建窗口"),
    ("N02", "关闭当前这个文档", "关闭"),
    ("N03", "把菜单栏显示出来", "显示菜单栏"),
    ("N04", "调整工具栏上有哪些按钮", "配置工具栏"),
    ("N05", "回到欢迎页面", "欢迎页面"),
    ("N06", "把文档导出成网页格式", "导出为 HTML"),
    ("N07", "切换到前一个文档", "上一个文档"),
    ("N08", "在整个项目的文件里搜索", "在文件中查找"),
    ("N09", "打印或者导出这个文档", "打印/导出"),
    ("N10", "把编辑区上下分成两个", "水平拆分"),
    ("N11", "给这个文档加一个打开密码", None),
    ("N12", "在文档里插入一个表格", None),
]


def main():
    recs = json.load(open(SNAP, encoding="utf-8"))["records"]
    by_norm = {}
    for r in recs:
        if r.get("name"):
            by_norm.setdefault(norm(r["name"]), []).append(r)
    tasks, truth, problems = [], {}, []
    for tid, intent, label in TASKS:
        if label is None:
            tasks.append({"task_id": tid, "intent": intent, "kind": "negative"})
            truth[tid] = {"kind": "negative", "acceptable_paths": []}
            continue
        matches = by_norm.get(norm(label), [])
        if not matches:
            problems.append(f"{tid}: no node named {label!r}")
            continue
        tasks.append({"task_id": tid, "intent": intent, "kind": "positive"})
        truth[tid] = {"kind": "positive",
                      "acceptable_paths": sorted(m["path"] for m in matches),
                      "acceptable": [{"path": m["path"], "role": m["role"], "name": m.get("name")}
                                     for m in matches]}
    if problems:
        raise SystemExit("unresolved tasks: " + "; ".join(problems))
    json.dump(tasks, open(HERE / "tasks.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(truth, open(HERE / "tasks_truth.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    freeze = {
        "snapshot": "logs/tree_frozen.json",
        "snapshot_sha256": hashlib.sha256(SNAP.read_bytes()).hexdigest(),
        "snapshot_nodes": len(recs),
        "tasks_sha256": hashlib.sha256((HERE / "tasks.json").read_bytes()).hexdigest(),
        "truth_sha256": hashlib.sha256((HERE / "tasks_truth.json").read_bytes()).hexdigest(),
        "retrieval_sha256": hashlib.sha256((HERE / "retrieval_config.json").read_bytes()).hexdigest(),
        "dev_tasks_excluded": True,
        "note": "12 new tasks; labels are absent from the 27-query dev set",
    }
    json.dump(freeze, open(HERE / "configs_freeze.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"froze {len(tasks)} tasks on {len(recs)} nodes; snapshot={freeze['snapshot_sha256'][:16]}")
    for t in tasks:
        print(f"  {t['task_id']} {t['kind']:8s} {t['intent']} -> {truth[t['task_id']]['acceptable_paths'][:3]}")


if __name__ == "__main__":
    main()
