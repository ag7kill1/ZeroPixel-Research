#!/usr/bin/env python3
"""Independent auditor for UEF v0.1 runs (ZP-UEF-Live-Smoke-001).

Re-derives everything the framework reports from the private events plus the frozen
manifest and the evaluator-only truth. It never imports uef: the canonical JSON hash is
re-implemented so a bug in uef.common.digest cannot hide itself.

Exit code 0 only when every check passes; any mismatch prints FAIL lines and exits 1.
"""
import argparse
import csv
import hashlib
import json
import sys
from decimal import Decimal

COUNTS = ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens",
          "prompt_cache_miss_tokens")


def canonical(value):
    """Same definition as UEF: sorted keys, compact UTF-8, no NaN, arrays keep order."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


class Audit:
    def __init__(self):
        self.failures, self.notes = [], []

    def check(self, ok, message):
        if not ok:
            self.failures.append(message)
        return ok

    def note(self, message):
        self.notes.append(message)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_events(path):
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    return [json.loads(line) for line in raw.splitlines() if line.strip()], not raw.endswith("\n")


def cost_of(event, pricing, audit):
    """Bill reported usage only. Inconsistent or missing cache split is billed as full miss."""
    prompt = event.get("prompt_tokens")
    completion = event.get("completion_tokens")
    hit = event.get("prompt_cache_hit_tokens")
    miss = event.get("prompt_cache_miss_tokens")
    if prompt is None or completion is None:
        return None
    if hit is None or miss is None:
        audit.note(f"attempt {event.get('attempt')}: cache split missing, billed as full miss")
        hit, miss = 0, prompt
    elif hit + miss != prompt:
        audit.note(f"attempt {event.get('attempt')}: hit+miss={hit + miss} != prompt={prompt}; "
                   "billed as full miss")
        hit, miss = 0, prompt
    rate = Decimal(pricing["uncached_input_per_million"]) / Decimal(1_000_000)
    hrate = Decimal(pricing["cache_hit_input_per_million"]) / Decimal(1_000_000)
    orate = Decimal(pricing["output_per_million"]) / Decimal(1_000_000)
    return Decimal(miss) * rate + Decimal(hit) * hrate + Decimal(completion) * orate


def negative_correct(outcome):
    """Only a legal abstain counts as a correct refusal."""
    return outcome == "abstain"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--events", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--score", required=True)
    ap.add_argument("--share")
    ap.add_argument("--seal")
    ap.add_argument("--calls-csv")
    args = ap.parse_args(argv)
    a = Audit()

    plan = load(args.plan)
    manifest = plan["manifest"]
    spec = manifest["spec"]
    truth = load(args.truth)
    score = load(args.score)
    events, torn = read_events(args.events)
    a.check(not torn, "events.jsonl has a torn tail")

    # 1. manifest / ledger / projection / score hashes (object digests, not file bytes)
    a.check(digest(manifest) == plan["sha256"], "manifest digest mismatch")
    if "truth" in manifest:
        a.check(digest(truth) == manifest["truth"], "truth digest mismatch")
    if args.seal:
        a.check(load(args.seal) == {"events": digest(events), "count": len(events)},
                "seal digest mismatch")
    if args.share:
        share = load(args.share)
        a.check(share["events_sha256"] == digest(share["events"]), "share projection digest mismatch")
        a.check(share["ledger"] == digest(events), "share ledger is not digest(full events)")
        a.check(share["manifest"] == plan["sha256"], "share manifest digest mismatch")
    a.check(score.get("manifest") == plan["sha256"], "score manifest digest mismatch")
    a.check(score.get("ledger") == digest(events), "score ledger is not digest(full events)")

    # 2. call pairing
    started = [e for e in events if e["event"] == "attempt_started"]
    finished = [e for e in events if e["event"] == "attempt_finished"]
    a.check(len(started) == len(finished),
            f"unpaired attempts: started={len(started)} finished={len(finished)}")
    a.check([e.get("attempt") for e in started] == [e.get("attempt") for e in finished],
            "attempt ids are not paired in order")

    # 3. usage: unknown stays unknown; a known subtotal is not a complete total
    per_field = {}
    for key in COUNTS:
        values = [e.get(key) for e in finished]
        reported = [v for v in values if v is not None]
        per_field[key] = {"reported": len(reported), "missing": len(values) - len(reported),
                          "known_sum": sum(reported) if reported else None,
                          "complete": len(reported) == len(values)}
    reported = score.get("usage", {})
    tokens = reported.get("tokens", {})
    a.check(reported.get("attempts") == len(finished), "score usage attempts mismatch")
    for key, agg in per_field.items():
        entry = tokens.get(key, {})
        if agg["complete"] and agg["known_sum"] is not None:
            a.check(entry.get("reported_sum") == agg["known_sum"], f"{key} total mismatch")
            a.check(entry.get("reported") == len(finished), f"{key} reported count mismatch")
        else:
            a.note(f"{key}: {agg['missing']} of {len(finished)} attempts unreported; "
                   "unknown is not zero")
            a.check(entry.get("reported") == agg["reported"], f"{key} reported count mismatch")

    # 4. cost: settle known usage, keep reservations for unknown usage
    pricing = spec["pricing"]
    settled, unknown = Decimal(0), 0
    for e in finished:
        c = cost_of(e, pricing, a)
        if c is None:
            unknown += 1
            a.note(f"attempt {e.get('attempt')} unknown cost; reservation kept")
        else:
            settled += c
    if unknown:
        a.check(score.get("usage", {}).get("cost_unknown") is True
                or score.get("mode") != "live",
                "unknown cost but score claims a complete total")

    # 5. full planned denominator; negatives only on a legal abstain
    units = spec["units"]
    by_id = {u["id"]: u for u in units}
    finished_units = [e for e in events if e["event"] == "unit_finished"]
    outcomes = {e["unit"]: e for e in finished_units}
    not_run = [u["id"] for u in units if u["id"] not in outcomes]
    a.check(len(outcomes) + len(not_run) == len(units), "planned denominator mismatch")

    positive = negative = correct_sel = correct_ref = 0
    for uid, u in by_id.items():
        acc = set(truth.get(u["task"], {}).get("acceptable", []))
        e = outcomes.get(uid)
        if not acc:
            negative += 1
            correct_ref += bool(e and negative_correct(e.get("outcome")))
        else:
            positive += 1
            correct_sel += bool(e and e.get("chosen") in acc)
    a.check(score.get("planned", len(units)) == len(units), "score planned denominator mismatch")
    a.check(len(outcomes) == len(finished_units) and set(outcomes) <= set(by_id),
            "duplicate or unplanned unit")
    a.check(sorted(r["unit"] for r in score.get("rows", [])) == sorted(by_id),
            "score rows differ from plan")
    for r in score.get("rows", []):
        uid = r["unit"]
        if uid not in by_id:
            continue
        acc = set(truth[by_id[uid]["task"]]["acceptable"])
        event = outcomes.get(uid, {})
        if event:
            a.check(r.get("outcome") == event["outcome"], f"{uid}: outcome mismatch")
        if not acc:
            a.check(r.get("correct_refusal") is negative_correct(event.get("outcome")),
                    f"{uid}: refusal mismatch")
        else:
            # UEF exports chosen_ok on rows, correct_selection on groups.
            # The chosen ID is private and must come from the ledger.
            a.check(r.get("chosen_ok", r.get("correct_selection")) is (event.get("chosen") in acc),
                    f"{uid}: selection scoring mismatch")

    # 6. optional CSV cross-check (history replay input)
    if args.calls_csv:
        with open(args.calls_csv, encoding="utf-8") as fh:
            calls = list(csv.DictReader(fh))
        a.check(len(calls) == len(finished), f"csv calls {len(calls)} != events {len(finished)}")
        if per_field["prompt_cache_miss_tokens"]["complete"]:
            a.check(sum(int(r["miss"]) for r in calls) == per_field["prompt_cache_miss_tokens"]["known_sum"],
                    "csv cache-miss total mismatch")

    print(json.dumps({"checks_failed": len(a.failures), "notes": a.notes,
                      "settled_cny": str(settled), "unknown_attempts": unknown,
                      "planned": len(units), "finished": len(finished_units), "not_run": len(not_run),
                      "positive": positive, "negative": negative,
                      "correct_selection": correct_sel, "correct_refusal": correct_ref},
                     ensure_ascii=False, indent=1))
    for f in a.failures:
        print("FAIL", f)
    return 0 if not a.failures else 1


if __name__ == "__main__":
    sys.exit(main())
