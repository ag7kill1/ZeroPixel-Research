#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot-C: build and freeze controlled initial observations.

For each task we construct three environments from REAL snapshot nodes only:
  E0 sufficient   : the acceptable entry is already among the 5 observed nodes
  E1 missing      : the entry is absent; its direct parent is observed (expand reaches it)
  E2 distractor   : entry absent; parent observed plus 2 semantically close siblings

Truth is used ONLY here, at construction time. The runtime never reads the env class,
the truth file or envs_meta.json. Observations are frozen (hash recorded) before any
real call; the pilot does not claim natural page-fault rates from this construction.
"""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
UP = REPO / "research" / "zp-exp-003"

TASKS = [
    ("T01", "保存文档"), ("T05", "查找文本"), ("T07", "撤销修改"), ("T08", "拆分视图"),
    ("T03", "打开文件"), ("T09", "配置快捷键"), ("T19", "关闭所有文档"), ("T21", "显示状态栏"),
]
K = 5


def load():
    records = json.load(open(UP / "logs" / "tree_frozen.json", encoding="utf-8"))["records"]
    truth = json.load(open(UP / "tasks" / "truth.json", encoding="utf-8"))
    by_path = {r["path"]: r for r in records}
    children = {}
    for r in records:
        parent = r["path"].rsplit(".", 1)[0]
        if parent in by_path:
            children.setdefault(parent, []).append(r["path"])
    return records, truth, by_path, children


def module_of(path, by_path):
    parts = path.split(".")
    for cut in range(len(parts), 1, -1):
        rec = by_path.get(".".join(parts[:cut]), {})
        parent = by_path.get(".".join(parts[:cut - 1]), {})
        if rec.get("role") == "menu item" and parent.get("role") == "menu bar":
            return rec.get("name")
    return None


def view(path, by_path, children):
    node = by_path[path]
    return {"id": path, "name": node.get("name") or "", "role": node["role"],
            "module": module_of(path, by_path), "children": len(children.get(path, []))}


def pick_primary(truth_entry, by_path):
    paths = truth_entry["acceptable_paths"]
    menu = [p for p in paths if by_path[p]["role"] == "menu item" and "." in p]
    for p in menu + paths:
        parent = p.rsplit(".", 1)[0]
        if parent in by_path:
            return p
    raise ValueError("no acceptable path with a parent")


def main():
    records, truth, by_path, children = load()
    envs, meta = {}, {}
    for task_id, label in TASKS:
        entry = truth[task_id]
        primary = pick_primary(entry, by_path)
        parent = primary.rsplit(".", 1)[0]
        siblings = [c for c in children.get(parent, []) if c != primary]
        if not siblings:
            raise SystemExit(f"{task_id}: parent {parent} has no sibling for E2")

        others = [r["path"] for r in records
                  if r["path"] not in {primary, parent} and r["role"] in ("menu item", "button")]
        fill = others[:12]

        e0_nodes = [primary] + [p for p in fill if p != primary][:K - 1]
        e1_nodes = [parent] + [p for p in fill if p not in (parent, primary)][:K - 1]
        e2_nodes = [parent] + siblings[:2] + [p for p in fill if p not in (parent, primary, *siblings)][:K - 3]

        for name, nodes in (("E0", e0_nodes), ("E1", e1_nodes), ("E2", e2_nodes)):
            assert len(nodes) == K, f"{task_id}/{name}: expected {K} nodes, got {len(nodes)}"
            assert len(set(nodes)) == K, f"{task_id}/{name}: duplicate nodes"
            assert all(n in by_path for n in nodes), f"{task_id}/{name}: fabricated node"
            contains = primary in nodes
            assert contains == (name == "E0"), f"{task_id}/{name}: truth containment mismatch"
            if name != "E0":
                assert parent in nodes, f"{task_id}/{name}: parent missing, unreachable by expand"
                assert primary in children[parent], f"{task_id}/{name}: expand cannot reach truth"
            envs.setdefault(task_id, {})[name] = [view(n, by_path, children) for n in nodes]
        meta[task_id] = {
            "label": label, "primary": primary, "parent": parent,
            "E0": {"kind": "sufficient", "contains_truth": True},
            "E1": {"kind": "missing", "contains_truth": False, "reachable_by_expand": parent},
            "E2": {"kind": "distractor", "contains_truth": False, "reachable_by_expand": parent,
                   "distractors": siblings[:2]},
        }
    (HERE / "envs.json").write_text(json.dumps(envs, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "envs_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    digest = hashlib.sha256((HERE / "envs.json").read_bytes()).hexdigest()
    (HERE / "envs.sha256").write_text(digest + "\n", encoding="utf-8")
    print(f"froze 8 tasks x 3 envs x {K} nodes, envs_sha256={digest[:16]}")
    for task_id, _ in TASKS:
        m = meta[task_id]
        print(f"  {task_id}: primary={m['primary']} parent={m['parent']}")


if __name__ == "__main__":
    main()
