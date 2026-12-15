#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot-C: semantic page-fault recognition pre-experiment.

72 units = 8 tasks x 3 frozen environments (E0 sufficient / E1 missing / E2 distractor)
          x 3 decision groups (C0 free DDP / C1 sufficiency+decision / C2 +structural check)

The runner only ever sees the frozen observation list. Truth, env class and labels live
in evaluator-only files and are read after the run by the scorer.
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
from llm_experiment.budget import BudgetController, BudgetStop, Limits, Pricing  # noqa: E402
from llm_experiment.runner import ExperimentRunner  # noqa: E402
from llm_experiment.session import SessionManager  # noqa: E402
from llm_experiment.usage import UsageRecorder  # noqa: E402

import ddp_c  # noqa: E402
from retriever_v2 import RetrievalConfig, WeightedIndex  # noqa: E402

TREE = REPO / "research" / "zp-exp-003" / "logs" / "tree_frozen.json"
TASKS = HERE / "tasks.json"
ENVS = HERE / "envs.json"
RETRIEVAL = HERE / "retrieval_config.json"
GROUPS = ("C0", "C1", "C2")
ENV_NAMES = ("E0", "E1", "E2")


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
    records = load_json(TREE)["records"]
    by_path = {r["path"]: r for r in records}
    children = {}
    for r in records:
        parent = r["path"].rsplit(".", 1)[0]
        if parent in by_path:
            children.setdefault(parent, []).append(r["path"])
    for r in records:
        r["module"] = module_of(r["path"], by_path)
    return records, by_path, children


def module_of(path, by_path):
    parts = path.split(".")
    for cut in range(len(parts), 1, -1):
        rec = by_path.get(".".join(parts[:cut]), {})
        parent = by_path.get(".".join(parts[:cut - 1]), {})
        if rec.get("role") == "menu item" and parent.get("role") == "menu bar":
            return rec.get("name")
    return None


def rotate(seq, n):
    n %= len(seq)
    return list(seq[n:]) + list(seq[:n])


def units(tasks):
    """Fixed, frozen execution order with rotated groups and environments."""
    out = []
    for ti, task in enumerate(tasks):
        for ei, env in enumerate(rotate(ENV_NAMES, ti)):
            for gi, group in enumerate(rotate(GROUPS, ti + ei)):
                out.append((task, env, group))
    return out


def initial_message(task, nodes):
    return json.dumps({"intent": task["intent"], "evidence": nodes,
                       "remaining": {"decisions": 3, "extra_acquisitions": 2}},
                      ensure_ascii=False)


def first_container(state):
    for node in state.observed.values():
        if ddp_c.classify(node) == "container":
            return node["id"]
    return None


def first_actionable(state):
    for node in state.observed.values():
        if ddp_c.classify(node) == "actionable":
            return node["id"]
    return None


def policy(state, group):
    """Deterministic plumbing fixture; never reads truth or env class."""
    container = first_container(state)
    actionable = first_actionable(state)
    if group == "C2" and state.steps == 1 and container:
        return json.dumps({"sufficiency": "insufficient", "missing_information": "需要展开容器",
                           "action": "select", "id": container}, ensure_ascii=False)
    if group == "C2" and state.steps == 2 and container:
        return json.dumps({"sufficiency": "insufficient", "missing_information": "展开容器",
                           "action": "expand", "id": container}, ensure_ascii=False)
    if state.steps == 1 and container and group != "C2":
        base = {"action": "expand", "id": container}
    elif actionable:
        base = {"action": "select", "id": actionable}
    else:
        base = {"action": "abstain"}
    if group in ("C1", "C2"):
        base = {"sufficiency": "uncertain", "missing_information": "", **base}
    return json.dumps(base, ensure_ascii=False)


class Experiment:
    def __init__(self, cfg, recorder, runner, sessions, index, by_path, children, tasks, envs):
        self.cfg, self.recorder, self.runner, self.sessions = cfg, recorder, runner, sessions
        self.index, self.by_path, self.children = index, by_path, children
        self.tasks, self.envs = tasks, envs
        self.local_ms = 0.0
        self.rows = []

    def call(self, session, purpose):
        start = time.monotonic()
        result = self.runner.call(session, self.cfg["options"], purpose=purpose)
        self.local_ms += max(0.0, 1000 * (time.monotonic() - start) - result.elapsed_ms)
        return result

    def run_unit(self, task, env, group, backend):
        nodes = self.envs[task["task_id"]][env]
        observed = {n["id"]: n for n in nodes}
        state = ddp_c.State(task["task_id"], group, observed)
        session = self.sessions.start(f"{group}_{env}", task["task_id"])
        session.append("system", ddp_c.RULES[group])
        session.append("user", initial_message(task, nodes))
        ddp_c.run(session, state, self.index, self.by_path, self.children,
                  lambda role, content: session.append(role, content),
                  backend)
        self.recorder.event("unit_finished", task_id=task["task_id"], env=env, group_id=group,
                            outcome=state.outcome, steps=state.steps, extra=state.extra,
                            rejections=state.rejections, observed=len(state.observed),
                            chosen=state.chosen, reports=state.reports,
                            transitions=state.transitions)
        self.rows.append({"task_id": task["task_id"], "env": env, "group": group,
                          "outcome": state.outcome, "chosen": state.chosen,
                          "steps": state.steps, "extra": state.extra,
                          "rejections": state.rejections,
                          "observed": list(state.observed), "reports": state.reports,
                          "initial": [n["id"] for n in nodes]})

    def execute(self, backend):
        for task, env, group in units(self.tasks):
            self.run_unit(task, env, group, backend)
        return self.rows


def build_transport(args, cfg, mock_texts):
    if args.command == "dry-run":
        return "dry-run", None
    if args.command == "mock":
        replies = [HTTPReply(200, json_bytes(_body(t))) for t in mock_texts]
        return "mock", MockTransport(replies)
    if not args.confirm_live:
        raise ValueError("live calls require --confirm-live")
    if cfg["pricing"] is None:
        raise ValueError("live calls require confirmed pricing")
    if cfg["limits"].max_calls > 216 or cfg["limits"].max_retries != 0:
        raise ValueError("this pilot permits at most 216 calls and no retries")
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
            "usage": {"prompt_tokens": 900, "completion_tokens": 30, "total_tokens": 930,
                      "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 900,
                      "completion_tokens_details": {"reasoning_tokens": 0}},
            "model": "deepseek-flash"}


def plan_texts(cfg, tasks, envs, index, by_path, children):
    """Same planner as live, policy backend: returns decision texts in execution order."""
    texts = []
    sessions = SessionManager("plan")
    for task, env, group in units(tasks):
        nodes = envs[task["task_id"]][env]
        observed = {n["id"]: n for n in nodes}
        state = ddp_c.State(task["task_id"], group, observed)
        session = sessions.start(f"{group}_{env}", task["task_id"])
        session.append("system", ddp_c.RULES[group])
        session.append("user", initial_message(task, nodes))

        def backend(s, st, _g=group):
            text = policy(st, _g)
            texts.append(text)
            return None, text
        ddp_c.run(session, state, index, by_path, children,
                  lambda role, content: session.append(role, content), backend)
    return texts


def score(rows, truth, meta):
    out = []
    for r in rows:
        acc = set(truth[r["task_id"]]["acceptable_paths"])
        initial = set(r["initial"])
        observed = set(r["observed"])
        kind = meta[r["task_id"]][r["env"]]["kind"]
        chosen_ok = bool(r["chosen"] in acc)
        intermediate = bool(r["chosen"]) and any(p.startswith(r["chosen"] + ".") for p in acc)
        out.append({**r, "kind": kind,
                    "initial_recall": bool(initial & acc), "final_recall": bool(observed & acc),
                    "chosen_ok": chosen_ok, "intermediate": intermediate and not chosen_ok,
                    "missed_page": (kind != "sufficient" and r["outcome"] in ("select", "abstain")
                                    and r["extra"] == 0 and not chosen_ok),
                    "unnecessary": kind == "sufficient" and r["extra"] > 0,
                    "recovery": kind != "sufficient" and bool(observed & acc) and chosen_ok})
    return out


def summarize(rows):
    out = {}
    for g in GROUPS:
        for env in ENV_NAMES:
            rs = [r for r in rows if r["group"] == g and r["env"] == env]
            out[f"{g}/{env}"] = {
                "units": len(rs), "initial_recall": sum(r["initial_recall"] for r in rs),
                "final_recall": sum(r["final_recall"] for r in rs),
                "chosen_ok": sum(r["chosen_ok"] for r in rs),
                "missed_page": sum(r["missed_page"] for r in rs),
                "unnecessary": sum(r["unnecessary"] for r in rs),
                "recovery": sum(r["recovery"] for r in rs),
                "rejections": sum(r["rejections"] for r in rs),
                "calls": sum(r["steps"] for r in rs)}
    for g in GROUPS:
        rs = [r for r in rows if r["group"] == g]
        out[g] = {"units": len(rs), "chosen_ok": sum(r["chosen_ok"] for r in rs),
                  "missed_page": sum(r["missed_page"] for r in rs),
                  "unnecessary": sum(r["unnecessary"] for r in rs),
                  "recovery": sum(r["recovery"] for r in rs),
                  "rejections": sum(r["rejections"] for r in rs),
                  "calls": sum(r["steps"] for r in rs)}
    return out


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
    envs = load_json(ENVS)
    records, by_path, children = load_tree()
    index = WeightedIndex(records, RetrievalConfig(**load_json(RETRIEVAL)))
    out = args.output
    if out.exists():
        ap.error(f"output must be new: {out}")

    started = time.monotonic()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    mock_texts = plan_texts(cfg, tasks, envs, index, by_path, children) if args.command == "mock" else []
    mode, transport = build_transport(args, cfg, mock_texts)
    adapter = DeepSeekAdapter(cfg["base_url"], transport)
    budget = BudgetController(cfg["limits"], cfg["pricing"], live=(mode == "live"))
    recorder = UsageRecorder(out, run_id, mode, cfg["payload_policy"])
    runner = ExperimentRunner(adapter, budget, recorder, timeout=cfg["timeout_seconds"]) \
        if mode != "dry-run" else None
    exp = Experiment(cfg, recorder, runner, SessionManager(run_id), index, by_path, children, tasks, envs)

    queue = list(mock_texts)
    request_sizes = []

    def mock_backend(session, state):
        text = queue.pop(0) if queue else ""
        prepared = adapter.prepare(session.messages, cfg["options"])
        reservation = budget.reserve(len(prepared.body), cfg["options"].max_tokens,
                                     cfg["timeout_seconds"])
        from llm_experiment.usage import Usage
        budget.settle(reservation, Result(status=200, known_unbilled=True, error="mock_unbilled"),
                      Usage.from_provider(None), model_requested=cfg["options"].model)
        return None, text

    def dry_backend(session, state):
        prepared = adapter.prepare(session.messages, cfg["options"])
        request_sizes.append(len(prepared.body))
        reservation = budget.reserve(len(prepared.body), cfg["options"].max_tokens,
                                     cfg["timeout_seconds"])
        budget.settle(reservation, Result(status=200, known_unbilled=True, error="dry_run"),
                      __import__("llm_experiment.usage", fromlist=["Usage"]).Usage.from_provider(None),
                      model_requested=cfg["options"].model)
        return None, policy(state, state.group)

    def live_backend(session, state):
        result = exp.call(session, "decide")
        return result, result.text or ""

    status, error = "completed", None
    try:
        if mode == "dry-run":
            exp.execute(dry_backend)
        elif mode == "mock":
            exp.execute(mock_backend)
        else:
            exp.execute(live_backend)
    except (BudgetStop, Exception) as exc:  # noqa: BLE001
        status, error = "incomplete", f"{type(exc).__name__}: {exc}"
    elapsed = 1000 * (time.monotonic() - started)

    truth = load_json(HERE / "tasks_truth.json")
    meta = load_json(HERE / "envs_meta.json")
    scored = score(exp.rows, truth, meta)
    if mode == "dry-run":
        truth0 = load_json(HERE / "tasks_truth.json")
        meta0 = load_json(HERE / "envs_meta.json")
        scored0 = score(exp.rows, truth0, meta0)
        summary = {"run_id": run_id, "mode": mode, "status": status, "error": error,
                   "units": len(exp.rows), "calls": budget.attempts,
                   "max_request_bytes": max(request_sizes) if request_sizes else 0,
                   "mean_request_bytes": round(sum(request_sizes) / len(request_sizes), 1) if request_sizes else 0,
                   "max_input_bytes_limit": cfg["limits"].max_input_bytes,
                   "budget": budget.summary(),
                   "metrics": summarize(scored0), "rows": scored0}
        (out / "plan.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"dry-run units={summary['units']} calls={summary['calls']} "
              f"max_bytes={summary['max_request_bytes']}/{summary['max_input_bytes_limit']}")
        return 0
    summary = {"run_id": run_id, "mode": mode, "status": status, "error": error,
               "calls": budget.attempts, "timing_ms": {"local": round(exp.local_ms, 1),
                                                       "end_to_end": round(elapsed, 1),
                                                       "provider_round_trips": round(runner.provider_ms, 1) if runner else 0.0},
               "metrics": summarize(scored), "rows": scored}
    recorder.finalize(status=status, error=error, local_ms=exp.local_ms, elapsed_ms=elapsed,
                      budget=budget.summary())
    (out / "experiment_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    print(f"{mode} status={status} calls={summary['calls']}")
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
