#!/usr/bin/env python3
"""Offline field-weight scan on the 27-query EXP-003 development set.

The 4 pilot tasks are NOT used here, so the frozen weights cannot be tuned to them.
Metric: recall@5 of the acceptable evidence for the dev queries.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # .../zp-exp-004a-pilot-c/scripts
ROOT = HERE.parent                                # .../zp-exp-004a-pilot-c
REPO = ROOT.parent.parent                         # repo root
sys.path.insert(0, str(ROOT))
from retriever_v2 import RetrievalConfig, WeightedIndex  # noqa: E402

UP = REPO / "research" / "zp-exp-003"
records = json.load(open(UP / "logs" / "tree_frozen.json", encoding="utf-8"))["records"]
queries = json.load(open(UP / "tasks" / "queries.json", encoding="utf-8"))
truth = json.load(open(UP / "tasks" / "truth.json", encoding="utf-8"))

rows = []
for nw in (1.0, 2.0, 4.0):
    for dw in (0.5, 1.0, 2.0):
        idx = WeightedIndex(records, RetrievalConfig(name_weight=nw, desc_weight=dw))
        hit = 0
        total = 0
        for q in queries:
            acc = truth[q["task_id"]]["acceptable_paths"]
            if not acc:
                continue
            total += 1
            top = [records[i]["path"] for _, i in idx.search([q["query"]], 5)]
            if set(top) & set(acc):
                hit += 1
        rows.append({"name_weight": nw, "desc_weight": dw, "recall@5": round(hit / total, 3),
                     "hits": hit, "queries": total})
rows.sort(key=lambda r: (-r["recall@5"], -r["name_weight"], r["desc_weight"]))
best = rows[0]
excluded = {"T01", "T05", "T07", "T08"}   # the four pilot tasks -> contamination check
clean = {}
for nw in (1.0, 2.0, 4.0):
    for dw in (0.5, 1.0, 2.0):
        idx = WeightedIndex(records, RetrievalConfig(name_weight=nw, desc_weight=dw))
        hit = total = 0
        for q in queries:
            if q["task_id"] in excluded:
                continue
            acc = truth[q["task_id"]]["acceptable_paths"]
            if not acc:
                continue
            total += 1
            top = [records[i]["path"] for _, i in idx.search([q["query"]], 5)]
            hit += bool(set(top) & set(acc))
        clean[f"{nw}/{dw}"] = round(hit / total, 3) if total else None
analysis = {"best": best, "scan": rows, "contaminated": True,
            "note": "the 27-query dev set CONTAINS T01/T05/T07/T08 (the four pilot tasks)",
            "clean_excluding_four": clean}
(ROOT / "results").mkdir(exist_ok=True)
json.dump(analysis, open(ROOT / "results" / "weight_scan.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("best", best, "clean_best", min(clean.items(), key=lambda kv: -kv[1]))
out = {"name_weight": best["name_weight"], "desc_weight": best["desc_weight"],
       "k1": 1.2, "b": 0.75, "per_term_pool": 20, "merge": "max"}
json.dump(out, open(HERE / "retrieval_config.json", "w", encoding="utf-8"), indent=1)
print("frozen:", out)
