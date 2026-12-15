#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot: exploratory pre-experiment entry point.

Three retrieval groups over the SAME frozen diagnostic tree, SAME 4 tasks, SAME
candidate cap and SAME final decision prompt:
  G0  global lexical retrieval (BM25 on the raw intent)
  G1  LLM rewrite -> global lexical retrieval
  G2  LLM rewrite -> minimal expert-memory routing -> targeted retrieval
      (falls back to global when the routed pool has no candidate)

Differences between G1 and G2 are ONLY the retrieval scope. The rewrite prompt,
candidate cap (K=5) and decision prompt are byte-identical.

This is exploratory engineering, not a research result. It never performs GUI
actions, never reads pixels, and never sends task truth to the model.

Subcommands
  dry-run  validate config, plan every request's bytes, no network, no credential
  mock     full 16-call flow against an in-memory transport
  live     real calls, requires --confirm-live and the exact approved endpoint
"""
import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "research" / "llm-interface"))
sys.path.insert(0, str(HERE / "scripts"))

from llm_experiment.adapter import (  # noqa: E402
    DeepSeekAdapter, HTTPReply, HTTPSTransport, MockTransport, Options, Result,
    endpoint_for, json_bytes,
)
from llm_experiment.budget import BudgetController, BudgetStop, Limits, Pricing  # noqa: E402
from llm_experiment.runner import ExperimentRunner  # noqa: E402
from llm_experiment.session import SessionManager  # noqa: E402
from llm_experiment.usage import Usage, UsageRecorder  # noqa: E402
from retrieval import BM25, bigrams, norm  # noqa: E402

K = 5                      # candidate cap, identical for all groups
TREE = REPO / "research" / "zp-exp-003" / "logs" / "tree_frozen.json"
EXPERT_MEMORY = HERE / "expert_memory.json"
TASKS = HERE / "tasks.json"
TRUTH = HERE / "tasks_truth.json"

REWRITE_SYSTEM = (
    "你是检索词生成器。只输出一个 JSON 对象，形如 "
    '{"terms":["最多五个中文关键词"],"category":"Document|Editing|Navigation|View|Tools|Settings|Help 之一"}。'
    "不要输出解释、标点说明或代码块。"
)
DECIDE_SYSTEM = (
    "你是界面入口选择器。根据用户意图与候选列表，选出最匹配的一个候选 id。"
    '只输出一个 JSON 对象：{"id":"候选 id 或 null"}。'
    "只能选择列表内出现的 id；都不合适时输出 null。不要输出解释或代码块。"
)


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_config(path):
    cfg = load_json(path)
    return {
        "base_url": cfg["base_url"],
        "options": Options(**cfg["options"]),
        "timeout_seconds": float(cfg["timeout_seconds"]),
        "seed": int(cfg["seed"]),
        "limits": Limits(**cfg["limits"]),
        "pricing": Pricing(**cfg["pricing"]) if cfg.get("pricing") else None,
        "payload_policy": cfg.get("payload_policy", "none"),
    }


def load_nodes():
    records = load_json(TREE)["records"]
    by_path = {r["path"]: r for r in records}
    for r in records:
        r["module"] = module_of(r["path"], by_path)
    return records, by_path


def module_of(path, by_path):
    parts = path.split(".")
    for cut in range(len(parts), 1, -1):
        rec = by_path.get(".".join(parts[:cut]), {})
        parent = by_path.get(".".join(parts[:cut - 1]), {})
        if rec.get("role") == "menu item" and parent.get("role") == "menu bar":
            return rec.get("name")
    return None


def candidate_view(r):
    return {"id": r["path"], "role": r["role"], "name": r.get("name") or "",
            "desc": (r.get("description") or "")[:40]}


def retrieve(bm25, records, query, pool=None, k=K):
    idxs = pool if pool is not None else range(len(records))
    _, cands = bm25.search(query, k, idxs)
    return [(score, i) for score, i in cands if score > 0]


def route(category, expert, records):
    modules = expert.get(category or "", [])
    if not modules:
        return [], True
    pool = [i for i, r in enumerate(records)
            if r.get("module") in modules or r.get("module") is None]
    return pool, False


def parse_json(text):
    if not text:
        return None, "empty"
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not match:
        return None, "no_json"
    try:
        return json.loads(match.group(0)), None
    except json.JSONDecodeError:
        return None, "bad_json"


def rewrite_prompt(intent):
    return [{"role": "system", "content": REWRITE_SYSTEM},
            {"role": "user", "content": f"用户意图：{intent}"}]


def decide_prompt(intent, view):
    return [{"role": "system", "content": DECIDE_SYSTEM},
            {"role": "user", "content": "用户意图：" + intent + "\n候选：" + json.dumps(view, ensure_ascii=False)}]


def mock_replies(tasks, nodes):
    """Deterministic scripted replies: rewrite echoes keywords, decision picks top-1."""
    bm25 = BM25.from_records(nodes)
    replies = []
    for t in tasks:
        cat = t["mock_category"]
        terms = t["mock_terms"]
        body = {"choices": [{"message": {"role": "assistant",
                                         "content": json.dumps({"terms": terms, "category": cat},
                                                               ensure_ascii=False)},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52,
                          "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 40,
                          "completion_tokens_details": {"reasoning_tokens": 0}},
                "model": "deepseek-flash"}
        replies.append(HTTPReply(200, json_bytes(body)))
    for t in tasks:
        cands = retrieve(bm25, nodes, t["intent"])
        pick = nodes[cands[0][1]]["path"] if cands else None
        for _ in range(3):
            body = {"choices": [{"message": {"role": "assistant",
                                              "content": json.dumps({"id": pick})},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 8, "total_tokens": 308,
                              "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 300,
                              "completion_tokens_details": {"reasoning_tokens": 0}},
                    "model": "deepseek-flash"}
            replies.append(HTTPReply(200, json_bytes(body)))
    return replies


def build_transport(args, cfg):
    if args.command == "dry-run":
        return "dry-run", None
    if args.command == "mock":
        if args.confirm_live or args.approve_endpoint:
            raise ValueError("Live approval flags require --live")
        return "mock", MockTransport(mock_replies(load_json(TASKS), load_nodes()[0]))
    # live: strict, explicit approvals; no bypass of the smoke guard is involved
    if not args.confirm_live:
        raise ValueError("Live calls require --confirm-live")
    if cfg["pricing"] is None:
        raise ValueError("Live calls require confirmed pricing from the official page")
    if cfg["limits"].max_calls > 20 or cfg["limits"].max_retries != 0:
        raise ValueError("The pilot permits at most 20 calls and no retries")
    endpoint = endpoint_for(cfg["base_url"])
    if args.approve_endpoint != endpoint:
        raise ValueError("Approve the exact HTTPS endpoint with --approve-endpoint")
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ValueError("Provide DEEPSEEK_API_KEY in the live process environment")
    return "live", HTTPSTransport(endpoint, approved_endpoint=args.approve_endpoint,
                                  confirmed=args.confirm_live, api_key=key)


def plan_calls(cfg, tasks, nodes):
    """dry-run: serialize every planned request and check the budget would accept it."""
    bm25 = BM25.from_records(nodes)
    out = []
    expert = load_json(EXPERT_MEMORY)
    for t in tasks:
        prepared = DeepSeekAdapter(cfg["base_url"], None).prepare(rewrite_prompt(t["intent"]),
                                                                  cfg["options"])
        out.append({"task_id": t["task_id"], "purpose": "rewrite", "bytes": len(prepared.body)})
        rw = " ".join(t.get("mock_terms", [])) or t["intent"]
        for group in ("G0", "G1", "G2"):
            pool = None
            if group == "G2":
                pool, _ = route(t.get("mock_category"), expert, nodes)
            query = t["intent"] if group == "G0" else rw
            cands = retrieve(bm25, nodes, query, pool)
            view = [candidate_view(nodes[i]) for _, i in cands]
            prepared = DeepSeekAdapter(cfg["base_url"], None).prepare(
                decide_prompt(t["intent"], view), cfg["options"])
            out.append({"task_id": t["task_id"], "group": group, "purpose": "decide",
                        "bytes": len(prepared.body)})
    budget = BudgetController(cfg["limits"], cfg["pricing"], live=False)
    for call in out:
        reservation = budget.reserve(call["bytes"], cfg["options"].max_tokens, cfg["timeout_seconds"])
        budget.settle(reservation, Result(status=200, known_unbilled=True, error="mock_unbilled"),
                      Usage.from_provider(None), model_requested="")
    worst = cfg["pricing"].estimate(cfg["pricing"].input_token_ceiling, cfg["options"].max_tokens) \
        * cfg["limits"].max_calls
    return out, worst


def run_flow(mode, cfg, args, out_dir, run_id):
    started = time.monotonic()
    records, by_path = load_nodes()
    bm25 = BM25.from_records(records)
    tasks = load_json(TASKS)
    truth = load_json(TRUTH)
    expert = load_json(EXPERT_MEMORY)
    expert_bytes = len(json_bytes(expert))
    if expert_bytes > 1024:
        raise ValueError("expert memory exceeds 1024 bytes")

    adapter = DeepSeekAdapter(cfg["base_url"], args.transport)
    budget = BudgetController(cfg["limits"], cfg["pricing"], live=(mode == "live"))
    recorder = UsageRecorder(out_dir, run_id, mode, cfg["payload_policy"])
    runner = ExperimentRunner(adapter, budget, recorder, timeout=cfg["timeout_seconds"])
    sessions = SessionManager(run_id)

    recorder.event("pilot_started", tasks=[t["task_id"] for t in tasks], k=K,
                   expert_bytes=expert_bytes, limits=asdict(cfg["limits"]),
                   pricing=asdict(cfg["pricing"]) if cfg["pricing"] else None,
                   groups=["G0", "G1", "G2"])

    def call(group, task_id, purpose, messages):
        session = sessions.start(group, task_id)
        for m in messages:
            session.append(m["role"], m["content"])
        before = budget.attempts
        result = runner.call(session, cfg["options"], purpose=purpose)
        recorder.event("pilot_call", group_id=group, task_id=task_id, purpose=purpose,
                       calls_made=budget.attempts - before, error=result.error,
                       text_len=len(result.text or ""))
        return result

    results = []
    for t in tasks:
        tid = t["task_id"]
        rewritten = call("G1", tid, "rewrite", rewrite_prompt(t["intent"]))
        payload, err = parse_json(rewritten.text)
        terms = (payload or {}).get("terms") or []
        category = (payload or {}).get("category")
        if not isinstance(terms, list) or not all(isinstance(x, str) for x in terms):
            terms, err = [], err or "bad_terms"
        query_rw = " ".join(terms).strip() or t["intent"]
        recorder.event("pilot_rewrite", task_id=tid, terms=terms, category=category,
                       parse_error=err, used_query=query_rw[:200])

        plans = {
            "G0": (t["intent"], None),
            "G1": (query_rw, None),
            "G2": (query_rw, category),
        }
        for group, (query, cat) in plans.items():
            route_fallback = False
            pool = None
            if group == "G2":
                pool, route_fallback = route(cat, expert, records)
            cands = retrieve(bm25, records, query, pool)
            if group == "G2" and not cands:
                cands, route_fallback = retrieve(bm25, records, query), True
            view = [candidate_view(records[i]) for _, i in cands]
            acc = set(truth[tid]["acceptable_paths"])
            cand_recall = any(records[i]["path"] in acc for _, i in cands)

            decision = call(group, tid, "decide", decide_prompt(t["intent"], view))
            chosen, derr = parse_json(decision.text)
            cid = (chosen or {}).get("id")
            if cid not in {c["id"] for c in view}:
                cid = None
            results.append({
                "task_id": tid, "group": group, "query_used": query[:200],
                "category": cat, "module_pool": pool is not None,
                "route_fallback": route_fallback, "candidates": [c["id"] for c in view],
                "candidate_recall": cand_recall, "chosen": cid,
                "chosen_ok": bool(cid and cid in acc), "parse_error": derr,
                "calls": budget.attempts,
            })
            recorder.event("pilot_result", task_id=tid, group_id=group,
                           candidate_ids=[c["id"] for c in view], candidate_recall=cand_recall,
                           chosen=cid, chosen_ok=bool(cid and cid in acc),
                           route_fallback=route_fallback, parse_error=derr)

    summary = {
        "run_id": run_id, "mode": mode, "tasks": len(tasks), "calls": budget.attempts,
        "expert_bytes": expert_bytes, "k": K,
        "groups": {g: {"candidate_recall": round(sum(r["candidate_recall"] for r in results if r["group"] == g) / len(tasks), 3),
                       "chosen_ok": sum(r["chosen_ok"] for r in results if r["group"] == g),
                       "route_fallbacks": sum(r["route_fallback"] for r in results if r["group"] == g)}
                   for g in ("G0", "G1", "G2")},
        "billing": budget.summary(),
        "results": results,
    }
    elapsed_ms = 1000 * (time.monotonic() - started)
    recorder.finalize(status="completed", error=None, local_ms=elapsed_ms,
                      elapsed_ms=elapsed_ms, budget=budget.summary())
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("dry-run", "mock", "live"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--approve-endpoint")
    args = parser.parse_args(argv)

    if args.command == "live" and not args.live:
        parser.error("live requires --live")
    cfg = load_config(args.config)
    mode, transport = build_transport(args, cfg)
    args.transport = transport

    out = args.output
    if out.exists():
        parser.error(f"output directory must be new: {out}")
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())

    if mode == "dry-run":
        calls, worst = plan_calls(cfg, load_json(TASKS), load_nodes()[0])
        out.mkdir(parents=True)
        report = {"mode": "dry-run", "calls": len(calls), "worst_case_cost": str(worst),
                  "cap": str(cfg["pricing"].cap) if cfg["pricing"] else None,
                  "per_call": calls,
                  "expert_bytes": len(json_bytes(load_json(EXPERT_MEMORY)))}
        (out / "plan.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"dry-run calls={len(calls)} worst_case_cost={worst} cap={report['cap']}")
        return 0

    summary = run_flow(mode, cfg, args, out, run_id)
    (out / "pilot_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{mode} calls={summary['calls']} groups={summary['groups']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
