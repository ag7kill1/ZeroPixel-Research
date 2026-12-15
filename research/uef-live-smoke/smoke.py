#!/usr/bin/env python3
"""UEF-Live-Smoke-001 minimal entry.

Default is fully offline and makes no network call. A real call additionally requires
--live --confirm-price --approve-endpoint <exact URL> and a DEEPSEEK_API_KEY in the
environment (never printed, never written, never committed).

One fully synthetic task, three synthetic nodes, one decision, output cap 32, no retry,
no GUI, no memory, no extra retrieval. Reuses UEF's manifest/engine/ledger/evaluator and
the shared model adapter; there is no second call or billing path.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "research" / "llm-interface"))

from llm_experiment.adapter import DeepSeekAdapter, HTTPSTransport  # noqa: E402
from uef.common import read, save  # noqa: E402
from uef.engine import DecisionEngine  # noqa: E402
from uef.evaluate import IndependentEvaluator  # noqa: E402
from uef.ledger import export  # noqa: E402
from uef.manifest import ExperimentManifest  # noqa: E402

ENDPOINT = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"

SPEC = {
    "base_url": "https://api.deepseek.com",
    "options": {"model": MODEL, "thinking": False, "max_tokens": 32},
    "limits": {"max_calls": 1, "max_input_bytes": 8192, "max_output_per_call": 32,
               "max_total_output": 32, "max_seconds": 60, "max_retries": 0},
    "pricing": {"currency": "CNY", "max_estimated_cost": "3.00",
                "uncached_input_per_million": "2.40", "output_per_million": "9.60",
                "cache_hit_input_per_million": "0.048", "input_token_ceiling": 1_000_000,
                "valid_from_utc": "2026-12-13T00:00:00Z",
                "valid_until_utc": "2026-12-14T00:00:00Z"},
    "price_source": "https://api-docs.deepseek.com/quick_start/pricing (fetched 2026-12-13)",
    "timeout_seconds": 60.0,
    "seed": 0,
    "split": "smoke",
    "retrieval": {"name_weight": 2, "desc_weight": 1},
    "nodes": [
        {"id": "n0", "name": "文件", "role": "menu", "actions": []},
        {"id": "n1", "name": "保存", "role": "menu item", "parent": "n0",
         "actions": ["Press"], "enabled": True},
        {"id": "n2", "name": "帮助", "role": "button", "actions": ["Press"]},
    ],
    "units": [{"id": "u1", "task": "t1", "group": "g1", "env": "e1", "k": 2,
               "steps": 1, "extra": 0, "repeat": 1, "initial": ["n0", "n1", "n2"],
               "intent": "保存"}],
}
TRUTH = {"t1": {"acceptable": ["n1"]}}
OFFLINE_REPLY = {
    "choices": [{"message": {"role": "assistant", "content": "{\"action\": \"select\", \"id\": \"n1\"}"},
                 "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 120, "completion_tokens": 8, "total_tokens": 128,
              "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 120,
              "completion_tokens_details": {"reasoning_tokens": 0}},
    "model": MODEL,
}


def outdir(path):
    p = Path(path)
    p.mkdir(parents=True, exist_ok=False)
    return p


def precheck(spec):
    price = spec["pricing"]
    reserve = (price["input_token_ceiling"] * float(price["uncached_input_per_million"])
               + spec["options"]["max_tokens"] * float(price["output_per_million"])) / 1_000_000
    return {"model": spec["options"]["model"], "endpoint": ENDPOINT,
            "max_calls": spec["limits"]["max_calls"], "max_tokens": spec["options"]["max_tokens"],
            "reservation_cny": round(reserve, 6), "cap_cny": price["max_estimated_cost"],
            "fits": reserve <= float(price["max_estimated_cost"])}


def build_manifest(path, live):
    if live:
        m = ExperimentManifest.freeze(SPEC, TRUTH, None)
    else:
        m = ExperimentManifest.freeze(SPEC, TRUTH, [{"body": OFFLINE_REPLY}])
    m.write(path)
    return m


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--confirm-price", action="store_true")
    ap.add_argument("--approve-endpoint")
    args = ap.parse_args(argv)
    check = precheck(SPEC)
    print(json.dumps(check, ensure_ascii=False))
    if not check["fits"]:
        print("STOP: worst single reservation exceeds the software cap")
        return 2
    root = outdir(args.output)

    if not args.live:
        m = build_manifest(root / "manifest_offline.json", live=False)
        ok = DecisionEngine(m, "mock", root / "run",
                            responses=[{"body": OFFLINE_REPLY}]).run()
        report = IndependentEvaluator().score(m, root / "run", TRUTH)
        save(root / "score.json", report)
        export(m, root / "run", root / "share.json")
        print("offline", "run_ok" if ok else "run_failed", "score", report["complete"])
        return 0 if ok and report["complete"] else 1

    if not (args.confirm_price and args.approve_endpoint == ENDPOINT):
        print("STOP: live requires --confirm-price and the exact approved endpoint")
        return 2
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        print("STOP: DEEPSEEK_API_KEY is not set")
        return 2
    m = build_manifest(root / "manifest_live.json", live=True)
    adapter = DeepSeekAdapter(SPEC["base_url"], HTTPSTransport(
        ENDPOINT, approved_endpoint=args.approve_endpoint, confirmed=args.confirm_price,
        api_key=key))
    engine = DecisionEngine(m, "live", root / "run", live_adapter=adapter)
    ok = engine.run()
    report = IndependentEvaluator().score(m, root / "run", TRUTH)
    save(root / "score.json", report)
    export(m, root / "run", root / "share.json")
    summary = read(root / "run" / "summary.json")
    print(json.dumps({"run_ok": ok, "complete": report["complete"],
                      "calls": summary.get("attempts_recorded"),
                      "cost_cny": summary.get("billing_estimate", {}).get("estimated_known_cost")},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
