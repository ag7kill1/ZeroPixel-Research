#!/usr/bin/env python3
"""ZP-EXP-004B: natural-observation, decision-driven perception.

D0    full projected tree (same node fields as the compressed groups), one decision
D1    frozen retriever Top-5, one decision
D1-L  frozen retriever Top-15, one decision
D2    Top-5 + DDP (select/search/expand/abstain), <=3 decisions, <=2 extra acquisitions

All groups share: model, task intent, node field projection, final-selection rule.
No sufficiency field, no expert memory, no persistent memory, no second model.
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
sys.path.insert(0, str(HERE))

from llm_experiment.adapter import (  # noqa: E402
    DeepSeekAdapter, HTTPReply, HTTPSTransport, MockTransport, Options, Result, endpoint_for, json_bytes,
)
from llm_experiment.budget import BudgetStop, Limits, Pricing  # noqa: E402
from budget_b import BudgetB  # noqa: E402
from llm_experiment.runner import ExperimentRunner  # noqa: E402
from llm_experiment.session import SessionManager  # noqa: E402
from llm_experiment.usage import Usage, UsageRecorder  # noqa: E402

import ddp_d  # noqa: E402
from retriever_v2 import RetrievalConfig, WeightedIndex  # noqa: E402

SNAP = HERE / "logs" / "tree_frozen.json"
TASKS = HERE / "tasks.json"
TRUTH = HERE / "tasks_truth.json"
RETRIEVAL = HERE / "retrieval_config.json"

GROUPS = ("D0", "D1", "D1L", "D2")
CAPS = {"D1": 5, "D1L": 15, "D2": 5}
REWRITE_SYSTEM = (
    "你是检索词生成器。只输出 JSON：{\"terms\":[\"2-3 个核心中文检索词\"]}。"
    "每词不超过 10 字，不要重复原句，不要解释。"
)
DECIDE_SYSTEM = (
    "你是界面入口选择器。根据用户意图与候选列表，选出最匹配的一个候选 id。"
    "只输出 JSON：{\"id\":\"候选 id\"}，没有合适候选时输出 {\"id\":null}。"
    "只能选列表内的 id，不要解释。"
)


def load_json(p):
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def load_config(path):
    c = load_json(path)
    return {"base_url": c["base_url"], "options": Options(**c["options"]),
            "timeout_seconds": float(c["timeout_seconds"]), "seed": int(c["seed"]),
            "limits": Limits(**c["limits"]),
            "pricing": Pricing(**c["pricing"]) if c.get("pricing") else None,
            "payload_policy": c.get("payload_policy", "none")}


def load_tree():
    recs = load_json(SNAP)["records"]
    by_path = {r["path"]: r for r in recs}
    children = {}
    for r in recs:
        parent = r["path"].rsplit(".", 1)[0]
        if parent in by_path:
            children.setdefault(parent, []).append(r["path"])
    for r in recs:
        r["module"] = module_of(r["path"], by_path)
    return recs, by_path, children


def module_of(path, by_path):
    parts = path.split(".")
    for cut in range(len(parts), 1, -1):
        rec = by_path.get(".".join(parts[:cut]), {})
        parent = by_path.get(".".join(parts[:cut - 1]), {})
        if rec.get("role") == "menu item" and parent.get("role") == "menu bar":
            return rec.get("name")
    return None


def node_view(r, children_count):
    return {"id": r["path"], "role": r["role"], "name": r.get("name") or "",
            "desc": (r.get("description") or "")[:40], "module": r.get("module"),
            "children": children_count}


def rewrite_messages(intent):
    return [{"role": "system", "content": REWRITE_SYSTEM},
            {"role": "user", "content": "用户意图：" + intent}]


def decide_messages(intent, evidence):
    return [{"role": "system", "content": DECIDE_SYSTEM},
            {"role": "user", "content": json.dumps({"intent": intent, "evidence": evidence},
                                                   ensure_ascii=False)}]


def parse_terms(text):
    p, err = ddp_d.parse(text)
    terms = (p or {}).get("terms")
    if not isinstance(terms, list) or not 2 <= len(terms) <= 3:
        return None, err or "bad_terms"
    out = [t.strip() for t in terms if isinstance(t, str) and t.strip() and len(t) <= 10]
    return (out, None) if len(out) >= 2 else (None, "bad_term")


def parse_choice(text):
    p, err = ddp_d.parse(text)
    if p is None:
        return None, err
    cid = p.get("id")
    if cid is not None and not isinstance(cid, str):
        return None, "bad_id"
    return cid, None


def units(tasks):
    """12 rewrites first, then per task the four groups in rotated order."""
    out = []
    for i, task in enumerate(tasks):
        order = [GROUPS[(i + j) % 4] for j in range(4)]
        out.append((task, None, "RW"))
        for g in order:
            out.append((task, g, g))
    return out


class Run:
    def __init__(self, cfg, recorder, runner, sessions, index, by_path, children, tasks, recs):
        self.cfg, self.recorder, self.runner, self.sessions = cfg, recorder, runner, sessions
        self.index, self.by_path, self.children = index, by_path, children
        self.tasks, self.recs = tasks, recs
        self.local_ms = 0.0
        self.rows = []

    def call(self, session, purpose):
        start = time.monotonic()
        result = self.runner.call(session, self.cfg["options"], purpose=purpose)
        self.local_ms += max(0.0, 1000 * (time.monotonic() - start) - result.elapsed_ms)
        return result

    def rewrite(self, task):
        s = self.sessions.start("RW", task["task_id"])
        for m in rewrite_messages(task["intent"]):
            s.append(m["role"], m["content"])
        r = self.call(s, "rewrite")
        terms, err = parse_terms(r.text)
        self.recorder.event("rewrite", task_id=task["task_id"], terms=terms, parse_error=err)
        return terms or [task["intent"][:4], task["intent"][4:8]]

    def one_shot(self, task, group, evidence, queue=None):
        s = self.sessions.start(group, task["task_id"])
        for m in decide_messages(task["intent"], evidence):
            s.append(m["role"], m["content"])
        if queue is not None:
            text = queue.pop(0) if queue else ""
            r = None
        else:
            r = self.call(s, "decide")
            text = r.text or ""
        chosen, err = parse_choice(text)
        ids = {e["id"] for e in evidence}
        if chosen is not None and chosen not in ids:
            chosen, err = None, "unobserved_id"
        self.recorder.event("unit", task_id=task["task_id"], group_id=group,
                            outcome="select" if chosen else "null", chosen=chosen, error=err)
        self.rows.append({"task_id": task["task_id"], "group": group, "outcome": "select" if chosen else "null",
                          "chosen": chosen, "steps": 1, "extra": 0, "initial": [e["id"] for e in evidence],
                          "observed": [e["id"] for e in evidence]})

    def ddp(self, task, evidence):
        observed = {e["id"]: e for e in evidence}
        state = ddp_d.State(task["task_id"], "C0", observed)
        s = self.sessions.start("D2", task["task_id"])
        s.append("system", ddp_d.RULES["C0"])
        s.append("user", json.dumps({"intent": task["intent"], "evidence": evidence,
                                     "remaining": {"decisions": 3, "extra_acquisitions": 2}},
                                    ensure_ascii=False))

        def call(sess, st):
            res = self.call(sess, "decide")
            return res, res.text or ""

        ddp_d.run(s, state, self.index, self.by_path, self.children,
                  lambda role, content: s.append(role, content), call)
        self.recorder.event("unit", task_id=task["task_id"], group_id="D2",
                            outcome=state.outcome, chosen=state.chosen, steps=state.steps,
                            extra=state.extra, transitions=state.transitions)
        self.rows.append({"task_id": task["task_id"], "group": "D2", "outcome": state.outcome,
                          "chosen": state.chosen, "steps": state.steps, "extra": state.extra,
                          "initial": list(observed)[:5], "observed": list(state.observed)})

    def run_all(self, backend):
        return backend(self)


def initial_evidence(index, terms, k, children):
    return [node_view(index.records[i], len(children.get(index.records[i]["path"], [])))
            for _, i in index.search(terms, k)]


def full_projection(recs, children):
    return [node_view(r, len(children.get(r["path"], []))) for r in recs]


def score(rows, truth):
    out = []
    for r in rows:
        acc = set(truth[r["task_id"]]["acceptable_paths"])
        initial, observed = set(r["initial"]), set(r["observed"])
        chosen = r["chosen"]
        ok = bool(chosen in acc) if chosen else False
        out.append({**r, "kind": truth[r["task_id"]]["kind"],
                    "initial_recall": bool(initial & acc),
                    "final_recall": bool(observed & acc),
                    "chosen_ok": ok,
                    "refused_negative": truth[r["task_id"]]["kind"] == "negative" and chosen is None,
                    "proactive": r["extra"] > 0,
                    "recovery": bool(observed & acc) and ok and not (initial & acc),
                    "unnecessary": False})
    return out


def summarize(rows):
    out = {}
    for g in GROUPS:
        rs = [r for r in rows if r["group"] == g]
        pos = [r for r in rs if r["kind"] == "positive"]
        neg = [r for r in rs if r["kind"] == "negative"]
        out[g] = {"units": len(rs), "initial_recall": sum(r["initial_recall"] for r in pos),
                  "final_recall": sum(r["final_recall"] for r in pos),
                  "chosen_ok": sum(r["chosen_ok"] for r in pos),
                  "negative_refused": f"{sum(r['refused_negative'] for r in neg)}/{len(neg)}",
                  "proactive": sum(r["proactive"] for r in rs),
                  "recovery": sum(r["recovery"] for r in rs),
                  "calls": sum(r["steps"] for r in rs)}
    return out


def build_transport(args, cfg, mock_texts):
    if args.command == "mock":
        return "mock", MockTransport([HTTPReply(200, json_bytes(_body(t))) for t in mock_texts])
    if not args.confirm_live:
        raise ValueError("live calls require --confirm-live")
    if cfg["pricing"] is None:
        raise ValueError("live calls require confirmed pricing")
    if cfg["limits"].max_calls > 84 or cfg["limits"].max_retries != 0:
        raise ValueError("this round permits at most 84 calls and no retries")
    endpoint = endpoint_for(cfg["base_url"])
    if args.approve_endpoint != endpoint:
        raise ValueError("approve the exact HTTPS endpoint")
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ValueError("provide DEEPSEEK_API_KEY")
    return "live", HTTPSTransport(endpoint, approved_endpoint=args.approve_endpoint,
                                  confirmed=args.confirm_live, api_key=key)


def _body(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 800, "completion_tokens": 20, "total_tokens": 820,
                      "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 800,
                      "completion_tokens_details": {"reasoning_tokens": 0}},
            "model": "deepseek-flash"}


def policy_terms(intent):
    return [intent[:4], intent[4:8]]


def policy_choice(evidence):
    return {"id": evidence[0]["id"] if evidence else None}


def policy_ddp(state):
    container = next((n["id"] for n in state.observed.values()
                      if ddp_d.classify(n) == "container"), None)
    actionable = next((n["id"] for n in state.observed.values()
                       if ddp_d.classify(n) == "actionable"), None)
    if state.steps == 1 and container:
        return {"action": "expand", "id": container}
    if actionable:
        return {"action": "select", "id": actionable}
    return {"action": "abstain"}


def plan_texts(tasks, index, children, full):
    """Same execution order as live, but with policy replies; returns reply texts."""
    texts = []
    for i, t in enumerate(tasks):
        terms = policy_terms(t["intent"])
        texts.append(json.dumps({"terms": terms}, ensure_ascii=False))
        for j in range(4):
            g = GROUPS[(i + j) % 4]
            if g == "D0":
                texts.append(json.dumps(policy_choice(full), ensure_ascii=False))
            elif g in ("D1", "D1L"):
                texts.append(json.dumps(policy_choice(initial_evidence(index, terms, CAPS[g], children)),
                                        ensure_ascii=False))
            else:
                ev = initial_evidence(index, terms, 5, children)
                observed = {e["id"]: e for e in ev}
                state = ddp_d.State(t["task_id"], "C0", observed)
                for _ in range(3):
                    if state.outcome:
                        break
                    d = policy_ddp(state)
                    texts.append(json.dumps(d, ensure_ascii=False))
                    if d["action"] == "select":
                        state.outcome = "select"
                    elif d["action"] == "abstain":
                        state.outcome = "abstain"
                    elif d["action"] == "expand":
                        state.steps += 1
                        state.expanded.add(d["id"])
                        for ch in children.get(d["id"], []):
                            if ch not in state.observed:
                                node = index.records[[r["path"] for r in index.records].index(ch)]
                                state.observed[ch] = node_view(node, len(children.get(ch, [])))
                    if d["action"] in ("expand", "search") and not state.outcome:
                        state.extra += 1
    return texts


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("dry-run", "mock", "live"))
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--confirm-live", action="store_true")
    ap.add_argument("--approve-endpoint")
    args = ap.parse_args(argv)
    if args.command == "live" and not args.live:
        ap.error("live requires --live")
    cfg = load_config(args.config)
    tasks = load_json(TASKS)
    truth = load_json(TRUTH)
    recs, by_path, children = load_tree()
    index = WeightedIndex(recs, RetrievalConfig(**load_json(RETRIEVAL)))
    out = args.output
    if out.exists():
        ap.error(f"output must be new: {out}")

    full = full_projection(recs, children)
    if args.command == "dry-run":
        out.mkdir(parents=True)
        adapter = DeepSeekAdapter(cfg["base_url"], None)
        sizes = {}
        for t in tasks:
            terms = [t["intent"][:4], t["intent"][4:8]]
            for g, k in (("D1", 5), ("D1L", 15), ("D2", 5)):
                ev = initial_evidence(index, terms, k, children)
                body = adapter.prepare(decide_messages(t["intent"], ev), cfg["options"]).body
                sizes.setdefault(g, []).append(len(body))
            body = adapter.prepare(decide_messages(t["intent"], full), cfg["options"]).body
            sizes.setdefault("D0", []).append(len(body))
            body = adapter.prepare(rewrite_messages(t["intent"]), cfg["options"]).body
            sizes.setdefault("RW", []).append(len(body))
        max_bytes = max(max(v) for v in sizes.values())
        calls = 12 * 5  # rewrite + 4 groups; D2 may use up to 3
        report = {"units": 12 * 4, "planned_calls_min": calls,
                  "planned_calls_max": 12 * 3 + 12 * 4,
                  "bytes_by_group": {g: {"max": max(v), "mean": round(sum(v) / len(v), 1)}
                                     for g, v in sizes.items()},
                  "max_request_bytes": max_bytes,
                  "recommended_ceiling_tokens": max_bytes,
                  "note": "tokens <= utf8 bytes, so bytes is a conservative token bound",
                  "max_input_bytes_limit": cfg["limits"].max_input_bytes,
                  "fits_input_limit": max_bytes <= cfg["limits"].max_input_bytes,
                  "retrieval": index.cfg.as_dict()}
        (out / "plan.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"dry-run units=48 max_calls={report['planned_calls_max']} max_bytes={max_bytes} "
              f"fits={report['fits_input_limit']}")
        return 0

    started = time.monotonic()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    texts = plan_texts(tasks, index, children, full) if args.command == "mock" else []
    mode, transport = build_transport(args, cfg, texts)
    adapter = DeepSeekAdapter(cfg["base_url"], transport)
    budget = BudgetB(cfg["limits"], cfg["pricing"], live=(mode == "live"))
    recorder = UsageRecorder(out, run_id, mode, cfg["payload_policy"])
    runner = ExperimentRunner(adapter, budget, recorder, timeout=cfg["timeout_seconds"])
    run = Run(cfg, recorder, runner, SessionManager(run_id), index, by_path, children, tasks, recs)
    queue = list(texts)

    def execute(r):
        for i, task in enumerate(tasks):
            terms = r.rewrite(task) if mode == "live" or mode == "mock" else policy_terms(task["intent"])
            for j in range(4):
                g = GROUPS[(i + j) % 4]
                if g == "D0":
                    r.one_shot(task, "D0", full)
                elif g in ("D1", "D1L"):
                    r.one_shot(task, g, initial_evidence(index, terms, CAPS[g], children))
                else:
                    ev = initial_evidence(index, terms, 5, children)
                    r.ddp(task, ev)
        return r.rows

    status, error = "completed", None
    try:
        if mode == "mock":
            rows = execute(run)
        else:
            rows = execute(run)
    except (BudgetStop, Exception) as exc:  # noqa: BLE001
        status, error = "incomplete", f"{type(exc).__name__}: {exc}"
        rows = run.rows
    elapsed = 1000 * (time.monotonic() - started)
    scored = score(rows, truth)
    summary = {"run_id": run_id, "mode": mode, "status": status, "error": error,
               "calls": budget.attempts,
               "timing_ms": {"local": round(run.local_ms, 1), "end_to_end": round(elapsed, 1),
                             "provider_round_trips": round(runner.provider_ms, 1)},
               "metrics": summarize(scored), "rows": scored}
    recorder.finalize(status=status, error=error, local_ms=run.local_ms, elapsed_ms=elapsed,
                      budget=budget.summary())
    (out / "experiment_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    print(f"{mode} status={status} calls={summary['calls']} metrics={json.dumps(summary['metrics'], ensure_ascii=False)}")
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
