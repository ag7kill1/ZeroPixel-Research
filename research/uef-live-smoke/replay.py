#!/usr/bin/env python3
"""Offline replay of EXP-004B's 63 historical calls against BudgetController's rule.

Rule (uef/llm_experiment/budget.py): before each send,
    settled_so_far + reservation(ceiling, max_tokens) <= cap
where reservation = ceiling*uncached_rate + max_tokens*output_rate,
and settlement adds the actual cost of that call.

Historical pricing is used for analysis only; it is NOT valid for a new live call.
"""
import csv, json
from decimal import Decimal

CALLS = "evidence/exp004b_live_calls.csv"
# Historical EXP-004B pricing (analysis only; NOT a valid live quote).
P = {"currency": "CNY", "max_estimated_cost": "5.00",
     "uncached_input_per_million": "2.40", "output_per_million": "9.60",
     "cache_hit_input_per_million": "0.048", "input_token_ceiling": 200000,
     "valid_from_utc": "2026-12-12T00:00:00Z", "valid_until_utc": "2026-12-13T00:00:00Z"}
CFG = {"options": {"max_tokens": 64}, "pricing": P}
CAP = Decimal(P["max_estimated_cost"])
U = Decimal(P["uncached_input_per_million"]) / 1_000_000
H = Decimal(P["cache_hit_input_per_million"]) / 1_000_000
O = Decimal(P["output_per_million"]) / 1_000_000
MAXTOK = CFG["options"]["max_tokens"]


def replay(ceiling, label, enable=True):
    rows = list(csv.DictReader(open(CALLS, encoding="utf-8")))
    settled = Decimal(0)
    out = []
    halt = None
    for i, r in enumerate(rows, 1):
        reserve = Decimal(ceiling) * U + Decimal(MAXTOK) * O
        if settled + reserve > CAP:
            halt = {"call": i, "settled": str(settled), "reservation": str(reserve),
                    "needed": str(settled + reserve)}
            break
        hit, miss = int(r["hit"]), int(r["miss"])
        prompt, comp = int(r["prompt"]), int(r["completion"])
        anomaly = hit + miss != prompt
        cost = Decimal(miss) * U + Decimal(hit) * H + Decimal(comp) * O
        settled += cost
        out.append({"call": i, "group": r["group"], "task": r["task_id"],
                    "prompt": prompt, "completion": comp, "hit": hit, "miss": miss,
                    "reservation": str(reserve), "settled_call": str(cost),
                    "settled_total": str(settled), "remaining": str(CAP - settled),
                    "cache_anomaly": anomaly})
    return {"label": label, "ceiling": ceiling, "enabled": enable,
            "calls_replayed": len(out), "halt": halt,
            "settled_total": str(settled), "cap": str(CAP), "rows": out}


scenarios = [
    replay(P["input_token_ceiling"], "configured_ceiling_200k"),
    replay(1_000_000, "model_context_1M"),
    replay(max(int(r["prompt"]) for r in csv.DictReader(open(CALLS, encoding="utf-8"))),
           "counterfactual_observed_max_prompt", enable=False),
]
summary = {
    "rule": "settled_total + this_reservation <= cap; each call settles its actual cost",
    "cap_cny": str(CAP),
    "max_tokens": MAXTOK,
    "history_note": "historical pricing, analysis only; not a valid live quote",
    "scenarios": [{k: v for k, v in s.items() if k != "rows"} for s in scenarios],
    "naive_sum_of_all_reservations": {
        "200k": str(Decimal(200000) * U * 63 + Decimal(MAXTOK) * O * 63),
        "1M": str(Decimal(1_000_000) * U * 63 + Decimal(MAXTOK) * O * 63),
        "note": "summing every reservation as if spent is NOT the BudgetController rule",
    },
}
json.dump(summary, open("replay_summary.json", "w"), ensure_ascii=False, indent=1)
for s in scenarios:
    print(f"{s['label']}: ceiling={s['ceiling']} calls={s['calls_replayed']} "
          f"settled={s['settled_total']} halt={s['halt']}")
print("naive sums:", summary["naive_sum_of_all_reservations"])
