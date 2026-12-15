#!/usr/bin/env python3
"""Aggregate a run's events.jsonl into per-group token / cache / latency / cost."""
import json
import sys
from collections import defaultdict
from pathlib import Path

run = Path(sys.argv[1])
rows = [json.loads(l) for l in (run / "events.jsonl").read_text(encoding="utf-8").splitlines()]
agg = defaultdict(lambda: {"calls": 0, "prompt": 0, "completion": 0, "hit": 0, "miss": 0, "ms": 0.0})
for e in rows:
    if e.get("event") != "attempt_finished":
        continue
    g = e.get("group_id") or "RW"
    a = agg[g]
    a["calls"] += 1
    a["prompt"] += e.get("prompt_tokens") or 0
    a["completion"] += e.get("completion_tokens") or 0
    a["hit"] += e.get("prompt_cache_hit_tokens") or 0
    a["miss"] += e.get("prompt_cache_miss_tokens") or 0
    a["ms"] += e.get("provider_round_trip_ms") or 0.0
for g in sorted(agg):
    a = agg[g]
    print(f"{g:4s} calls={a['calls']:2d} prompt={a['prompt']:5d} hit={a['hit']:4d} miss={a['miss']:5d} "
          f"completion={a['completion']:3d} provider_ms={a['ms']:8.1f}")
json.dump({g: agg[g] for g in agg}, open(run / "per_group.json", "w"), ensure_ascii=False, indent=1)
