"""Read packaged inputs, never import or write to a historical experiment."""
import argparse
import csv
import hashlib
import io
import itertools
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from .common import save, selected

PILOTS = {
    "A": ("0404d6807afc9e73bf95ee02303fa999eb0e0cba", "", "G"),
    "B": ("7f746a83986229d7cb5293bee1cbfd740d5c9625", "-b", "B"),
    "C": ("3d6f9b77251174809146e6a3065f2dcb8e865f1d", "-c", "C"),
}

def require(ok, message):
    if not ok:
        raise ValueError(message)


def totals(calls, prices):
    def total(key):
        values = [r.get(key) for r in calls]
        if any(v in (None, "") for v in values):
            raise ValueError("unreported historical " + key)
        numbers = [int(v) for v in values]
        require(min(numbers) >= 0, "negative usage")
        return sum(numbers)

    p, o, h, m = map(total, ("prompt_tokens", "completion_tokens", "cache_hit", "cache_miss"))
    require(all(int(r["prompt_tokens"]) == int(r["cache_hit"]) + int(r["cache_miss"])
                for r in calls), "cache mismatch")
    rate, discount, output = (Decimal(prices[k + "_per_million"]) for k in
                              ("uncached_input", "cache_hit_input", "output"))
    cost = (m * rate + h * discount + o * output) / 1_000_000
    return dict(calls=len(calls), prompt=p, completion=o, hit=h, miss=m, estimated_cny=str(cost),
                all_miss_cny=str((p * rate + o * output) / 1_000_000),
                provider_ms=str(sum(Decimal(r["provider_ms"]) for r in calls)))


def audit(pilot):
    rev, suffix, prefix = PILOTS[pilot]
    base = "research/zp-exp-004a-pilot" + suffix
    hashes = {}
    expected_hashes = json.loads(
        (Path(__file__).resolve().parents[1] / "verification/history.json").read_bytes()
    )["pilots"][pilot]["sha256"]

    def blob(name):
        data = (Path(__file__).resolve().parents[3] / base / name).read_bytes()
        hashes[name] = hashlib.sha256(data).hexdigest()
        require(hashes[name] == expected_hashes[name], f"historical input changed: {base}/{name}")
        return data.decode("utf8")

    summary = json.loads(blob("results/live_summary.json"))
    calls = list(csv.DictReader(io.StringIO(blob("results/live_calls.csv"))))
    truth = json.loads(blob("tasks_truth.json"))
    tasks = [t["task_id"] for t in json.loads(blob("tasks.json"))]
    cfg = json.loads(blob("config.example.json"))
    prices = cfg["pricing"]
    envs = json.loads(blob("envs.json")) if pilot == "C" else None
    groups = [prefix + str(i) for i in range(3)]
    labels = ["E0", "E1", "E2"] if envs else [""]
    plan = set(itertools.product(tasks, groups, labels))
    units = summary.get("rows", summary.get("tasks"))
    expected, observed, rewrites = Counter(), Counter(), Counter()
    breakdown = defaultdict(list)
    scores, failures, extra = defaultdict(Counter), [], Counter()
    candidates = {}
    for index, u in enumerate(units):
        t, g, e = u["task_id"], u["group"], u.get("env", "")
        key = t, g, e
        require(key in plan and key not in expected, f"unexpected unit {key}")
        expected[key] = u.get("steps", 1)
        acc = set(truth[t]["acceptable_paths"])
        ok = selected(u["chosen"], acc)
        require(ok == u["chosen_ok"], f"score mismatch {key}")
        if not ok:
            failures.append(dict(unit="/".join(filter(None, key)), row=index + 1,
                                 outcome=u.get("outcome", u.get("terminated", "mismatch"))))
        if pilot == "A":
            ids = candidates[t, g] = set(u["candidates"])
            require(bool(ids & acc) == u["candidate_recall"], "candidate mismatch")
            require(u["chosen"] is None or u["chosen"] in ids, "unobserved choice")
        if envs:
            nodes = envs[t][e]
            require(bool(acc.intersection(n["id"] for n in nodes)) == u["initial_recall"]
                    == (e == "E0"), "environment mismatch")
            if g == "C0":
                extra["first_role_predicts_missing"] += (nodes[0]["role"] == "popup menu") == (e != "E0")
            if e != "E0":
                extra[g + "_acquired"] += u["extra"] > 0
                extra[g + "_first_insufficient"] += u["reports"][:1] == ["insufficient"]
                extra[g + "_original_missed_page"] += u["missed_page"]
            extra[g + "_bad_query_shape"] += u["outcome"] == "invalid_decision:bad_query_shape"
            extra[g + "_rejections"] += u["rejections"]
        for cell in ([g, g + "/" + e] if e else [g]):
            scores[cell].update(units=1, chosen_ok=int(ok),
                                initial_hits=int(u.get("initial_recall", u.get("candidate_recall"))))
    if candidates:
        for left, right in zip(groups, groups[1:]):
            extra[left + "_" + right + "_changed_sets"] = sum(
                candidates[t, left] != candidates[t, right] for t in tasks)
    for r in calls:
        t = r["task_id"]
        purpose = r.get("purpose", "decide")
        if purpose == "rewrite":
            rewrites[t] += 1
            g = "RW"
        else:
            require(purpose == "decide", "unexpected purpose")
            g, _, e = (r.get("group") or r["group_env"]).partition("_")
            observed[t, g, e] += 1
        breakdown[g].append(r)
    require(set(expected) == plan and expected == observed, "incomplete plan or attempt mismatch")
    require(rewrites == Counter([] if envs else tasks), "shared rewrite mismatch")
    usage = totals(calls, prices)
    billing = summary["billing"]
    require(usage["calls"] == billing["attempts"] <= cfg["limits"]["max_calls"]
            and Decimal(usage["estimated_cny"]) == Decimal(billing["estimated_known_cost"]), "billing")
    for key, field in zip(("prompt", "completion", "hit", "miss"),
                          ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens",
                           "prompt_cache_miss_tokens")):
        require(usage[key] == summary["tokens"][field]["reported_sum"], field)
    require(usage["prompt"] + usage["completion"] == summary["tokens"]["total_tokens"]["reported_sum"],
            "total_tokens")
    for cell, counts in scores.items():
        reference = summary["metrics" if envs else "groups"][cell]
        require(counts["chosen_ok"] == reference["chosen_ok"], "group score")
    return dict(commit=rev, path=base, sha256=hashes, units=len(plan), scores=scores,
                usage=usage, by_purpose={g: totals(rs, prices) for g, rs in breakdown.items()},
                failures=failures, checks=extra)


def review():
    audits = {p: audit(p) for p in PILOTS}
    usages = [a["usage"] for a in audits.values()]
    return dict(version="uef-0.1", pilots=audits, units=sum(a["units"] for a in audits.values()),
                calls=sum(u["calls"] for u in usages),
                tokens=sum(u["prompt"] + u["completion"] for u in usages),
                estimated_cny=format(sum(Decimal(u["estimated_cny"]) for u in usages), ".9f"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    report = review()
    save(output, report)
    print({k: v for k, v in report.items() if k != "pilots"})
