#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot-B: decision-driven perception pre-experiment.

Groups (same model, params, evidence format, termination rule):
  B0  improved retriever, Top-5, exactly one final decision
  B1  improved retriever, Top-15, exactly one final decision
  B2  improved retriever, initial Top-5, <=2 extra read-only acquisitions, <=3 decisions

P0 fixes over Pilot A:
  * one planner drives dry-run, mock and live, so mock reply order == live call order
  * timing splits local / provider / end-to-end
  * strict decision validation (action, id, query shape, duplicates)
  * aborts finalize as `incomplete` and keep the events already written
  * the original Pilot A directory is never touched

Usage: experiment.py dry-run|mock|live --config ... --output ...
"""
import argparse
import json
import os
import re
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
from llm_experiment.usage import Usage, UsageRecorder  # noqa: E402

import ddp  # noqa: E402
from retriever_v2 import RetrievalConfig, WeightedIndex  # noqa: E402

TREE = REPO / "research" / "zp-exp-003" / "logs" / "tree_frozen.json"
TASKS = HERE / "tasks.json"
TRUTH = HERE / "tasks_truth.json"
RETRIEVAL = HERE / "retrieval_config.json"

GROUPS = {
    "B0": {"k": 5, "max_steps": 1, "max_extra": 0},
    "B1": {"k": 15, "max_steps": 1, "max_extra": 0},
    "B2": {"k": 5, "max_steps": 3, "max_extra": 2},
}
REWRITE_SYSTEM = (
    "你是检索词生成器。只输出一个 JSON 对象："
    '{"terms":["2-3 个核心中文检索词"]}。'
    "每个词不超过 10 字，不要重复用户原句，不要输出解释或代码块。"
)


def load_json(p):
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def load_config(path):
    cfg = load_json(path)
    return {"base_url": cfg["base_url"], "options": Options(**cfg["options"]),
            "timeout_seconds": float(cfg["timeout_seconds"]), "seed": int(cfg["seed"]),
            "limits": Limits(**cfg["limits"]),
            "pricing": Pricing(**cfg["pricing"]) if cfg.get("pricing") else None,
            "payload_policy": cfg.get("payload_policy", "none")}


def load_tree():
    records = load_json(TREE)["records"]
    by_path = {r["path"]: r for r in records}
    for r in records:
        r["module"] = module_of(r["path"], by_path)
    children = {}
    for r in records:
        parent = r["path"].rsplit(".", 1)[0]
        if parent in by_path:
            children.setdefault(parent, []).append(r["path"])
    return records, by_path, children


def module_of(path, by_path):
    parts = path.split(".")
    for cut in range(len(parts), 1, -1):
        rec = by_path.get(".".join(parts[:cut]), {})
        parent = by_path.get(".".join(parts[:cut - 1]), {})
        if rec.get("role") == "menu item" and parent.get("role") == "menu bar":
            return rec.get("name")
    return None


def rewrite_messages(intent):
    return [{"role": "system", "content": REWRITE_SYSTEM},
            {"role": "user", "content": "用户意图：" + intent}]


def parse_terms(text):
    payload, err = ddp.parse(text)
    terms = (payload or {}).get("terms")
    if not isinstance(terms, list) or not 2 <= len(terms) <= 3:
        return None, err or "bad_terms"
    out = []
    for t in terms:
        if not isinstance(t, str) or not t.strip() or len(t) > 10:
            return None, "bad_term"
        out.append(t.strip())
    return out, None


def initial_observed(index, terms, k, children):
    observed = {}
    for _, i in index.search(terms, k):
        node = index.records[i]
        observed[node["path"]] = ddp.view(node, len(children.get(node["path"], [])))
    return observed


def policy_rewrite(intent):
    """Plumbing fixture only: two generic slices, never tuned to a task."""
    return json.dumps({"terms": [intent[:4], intent[4:8]]}, ensure_ascii=False)


def policy_decision(state, terms):
    if not state.observed:
        return json.dumps({"action": "abstain"})
    ids = list(state.observed)
    if state.group in ("B0", "B1"):
        return json.dumps({"action": "select", "id": ids[0]}, ensure_ascii=False)
    if state.steps == 1:
        return json.dumps({"action": "search", "query": [terms[0]]}, ensure_ascii=False)
    if state.steps == 2:
        return json.dumps({"action": "expand", "id": ids[0]}, ensure_ascii=False)
    return json.dumps({"action": "select", "id": ids[-1]}, ensure_ascii=False)


class Run:
    def __init__(self, cfg, recorder, runner, sessions, index, by_path, children, tasks, truth,
                 rewrite_texts, decision_texts=None):
        self.cfg, self.recorder, self.runner, self.sessions = cfg, recorder, runner, sessions
        self.index, self.by_path, self.children = index, by_path, children
        self.tasks, self.truth = tasks, truth
        self.rewrite_texts = rewrite_texts
        self.decision_texts = decision_texts
        self.local_ms = 0.0
        self.rows = []

    def _call(self, session, purpose, mock_index=None):
        start = time.monotonic()
        result = self.runner.call(session, self.cfg["options"], purpose=purpose)
        self.local_ms += max(0.0, 1000 * (time.monotonic() - start) - result.elapsed_ms)
        return result

    def rewrite_all(self):
        terms = {}
        for i, task in enumerate(self.tasks):
            session = self.sessions.start("RW", task["task_id"])
            for m in rewrite_messages(task["intent"]):
                session.append(m["role"], m["content"])
            res = self._call(session, "rewrite")
            parsed, err = parse_terms(res.text)
            self.recorder.event("rewrite", task_id=task["task_id"], terms=parsed,
                                parse_error=err, text_len=len(res.text or ""))
            terms[task["task_id"]] = parsed or [task["intent"][:4]]
        return terms

    def run_group_task(self, task, group, terms):
        cfg = GROUPS[group]
        observed = initial_observed(self.index, terms, cfg["k"], self.children)
        state = ddp.State(task["task_id"], group, observed, cfg["k"], cfg["max_steps"], cfg["max_extra"])
        session = self.sessions.start(group, task["task_id"])
        session.append("system", ddp.RULES)
        rw = json.dumps({"terms": terms}, ensure_ascii=False)
        session.append("user", json.dumps(
            {"intent": task["intent"], "rewritten_terms": terms,
             "evidence": list(observed.values()),
             "remaining": {"decisions": state.max_steps, "extra_acquisitions": state.max_extra}},
            ensure_ascii=False))
        initial_ids = set(observed)

        out = ddp.run(session, state, self.index, self.by_path, self.children,
                      lambda role, content: session.append(role, content),
                      lambda s: (lambda r: (r, r.text or ""))(self._call(s, "decide")))

        truth = self.truth[task["task_id"]]
        acc = set(truth["acceptable_paths"])
        chosen = out["chosen"]
        intermediate = bool(chosen) and any(
            p.startswith(chosen + ".") for p in acc) and chosen not in acc
        self.recorder.event("decision_run", task_id=task["task_id"], group_id=group,
                            terminated=out["terminated"], chosen=chosen,
                            initial_recall=bool(initial_ids & acc),
                            final_recall=bool(set(state.observed) & acc),
                            transitions=state.transitions,
                            observed=len(state.observed), invalid=state.invalid, loops=state.loops)
        self.rows.append({
            "task_id": task["task_id"], "group": group, "k": cfg["k"],
            "initial_recall": bool(initial_ids & acc),
            "final_recall": bool(set(state.observed) & acc),
            "chosen": chosen, "chosen_ok": bool(chosen in acc),
            "intermediate": intermediate,
            "terminated": out["terminated"], "observed": len(state.observed),
            "extra": state.extra, "invalid": state.invalid, "loops": state.loops,
            "steps": state.steps,
        })

    def run_all(self):
        terms = self.rewrite_all()
        for i, task in enumerate(self.tasks):
            order = [("B0", "B1", "B2")[(i + j) % 3] for j in range(3)]
            for group in order:
                self.run_group_task(task, group, terms[task["task_id"]])
        return self.rows


def summarize(rows, tasks):
    out = {}
    for g in GROUPS:
        rs = [r for r in rows if r["group"] == g]
        init_recall = sum(r["initial_recall"] for r in rs)
        final_recall = sum(r["final_recall"] for r in rs)
        ok = sum(r["chosen_ok"] for r in rs)
        proactive = sum(1 for r in rs if r["extra"] > 0)
        recover = sum(1 for r in rs if not r["initial_recall"] and r["chosen_ok"])
        out[g] = {"tasks": len(rs), "initial_recall": init_recall, "final_recall": final_recall,
                  "chosen_ok": ok, "intermediate_only": sum(r["intermediate"] for r in rs if not r["chosen_ok"]),
                  "proactive": proactive, "recovered": recover,
                  "invalid": sum(r["invalid"] for r in rs), "loops": sum(r["loops"] for r in rs)}
    return out


def build_transport(args, cfg, mock_texts):
    if args.command == "dry-run":
        return "dry-run", None
    if args.command == "mock":
        if args.confirm_live or args.approve_endpoint:
            raise ValueError("live approval flags require --live")
        replies = [HTTPReply(200, json_bytes(_reply_body(t, 40, 12))) for t in mock_texts]
        return "mock", MockTransport(replies)
    if not args.confirm_live:
        raise ValueError("live calls require --confirm-live")
    if cfg["pricing"] is None:
        raise ValueError("live calls require confirmed pricing")
    if cfg["limits"].max_calls > 24 or cfg["limits"].max_retries != 0:
        raise ValueError("this pilot permits at most 24 calls and no retries")
    endpoint = endpoint_for(cfg["base_url"])
    if args.approve_endpoint != endpoint:
        raise ValueError("approve the exact HTTPS endpoint")
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ValueError("provide DEEPSEEK_API_KEY in the live process environment")
    return "live", HTTPSTransport(endpoint, approved_endpoint=args.approve_endpoint,
                                  confirmed=args.confirm_live, api_key=key)


def _reply_body(text, prompt_tokens, completion_tokens):
    return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                      "total_tokens": prompt_tokens + completion_tokens,
                      "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": prompt_tokens,
                      "completion_tokens_details": {"reasoning_tokens": 0}},
            "model": "deepseek-flash"}


def planning_texts(cfg, tasks, index, by_path, children):
    """Run the exact same planner with a policy backend to collect rewrite/decision texts."""
    sessions = SessionManager("plan")
    texts = []
    for task in tasks:
        texts.append(("rewrite", policy_rewrite(task["intent"])))
    terms = {t["task_id"]: parse_terms(policy_rewrite(t["intent"]))[0] for t in tasks}
    for i, task in enumerate(tasks):
        order = [("B0", "B1", "B2")[(i + j) % 3] for j in range(3)]
        for group in order:
            cfg_g = GROUPS[group]
            observed = initial_observed(index, terms[task["task_id"]], cfg_g["k"], children)
            state = ddp.State(task["task_id"], group, observed, cfg_g["k"],
                              cfg_g["max_steps"], cfg_g["max_extra"])
            session = sessions.start(group, task["task_id"])
            session.append("system", ddp.RULES)
            session.append("user", json.dumps(
                {"intent": task["intent"], "rewritten_terms": terms[task["task_id"]],
                 "evidence": list(observed.values()),
                 "remaining": {"decisions": state.max_steps, "extra_acquisitions": state.max_extra}},
                ensure_ascii=False))
            def dec(s, _state=state, _terms=terms[task["task_id"]]):
                text = policy_decision(_state, _terms)
                texts.append(("decide", text))
                return None, text
            ddp.run(session, state, index, by_path, children,
                    lambda role, content: session.append(role, content), dec)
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
    tasks, truth = load_json(TASKS), load_json(TRUTH)
    records, by_path, children = load_tree()
    index = WeightedIndex(records, RetrievalConfig(**load_json(RETRIEVAL)))
    out = args.output
    if out.exists():
        ap.error(f"output must be new: {out}")

    plan = planning_texts(cfg, tasks, index, by_path, children)
    mock_texts = [t for _, t in plan if t is not None]
    mode, transport = build_transport(args, cfg, mock_texts)

    if mode == "dry-run":
        out.mkdir(parents=True)
        adapter = DeepSeekAdapter(cfg["base_url"], None)
        # worst-case per call uses the configured input ceiling
        worst = cfg["pricing"].estimate(cfg["pricing"].input_token_ceiling,
                                        cfg["options"].max_tokens) * len(plan)
        report = {"mode": "dry-run", "calls": len(plan), "calls_by_kind":
                  {"rewrite": sum(1 for k, _ in plan if k == "rewrite"),
                   "decide": sum(1 for k, _ in plan if k == "decide")},
                  "worst_case_cost": str(worst),
                  "cap": str(cfg["pricing"].cap) if cfg["pricing"] else None,
                  "retrieval": index.cfg.as_dict(), "groups": GROUPS}
        (out / "plan.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
        print(f"dry-run calls={len(plan)} worst={worst} cap={report['cap']}")
        return 0

    started = time.monotonic()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    adapter = DeepSeekAdapter(cfg["base_url"], transport)
    budget = BudgetController(cfg["limits"], cfg["pricing"], live=(mode == "live"))
    recorder = UsageRecorder(out, run_id, mode, cfg["payload_policy"])
    runner = ExperimentRunner(adapter, budget, recorder, timeout=cfg["timeout_seconds"])
    sessions = SessionManager(run_id)
    run = Run(cfg, recorder, runner, sessions, index, by_path, children, tasks, truth,
              [t for k, t in plan if k == "rewrite"],
              decision_texts=[t for k, t in plan if k == "decide"] if mode == "mock" else None)
    status, error = "completed", None
    try:
        rows = run.run_all()
    except (BudgetStop, Exception) as exc:  # noqa: BLE001 - must preserve partial logs
        rows = run.rows
        status, error = "incomplete", f"{type(exc).__name__}: {exc}"
    elapsed = 1000 * (time.monotonic() - started)
    summary = {"run_id": run_id, "mode": mode, "status": status, "error": error,
               "calls": budget.attempts, "groups": summarize(rows, tasks),
               "timing_ms": {"local": round(run.local_ms, 1), "end_to_end": round(elapsed, 1),
                             "provider_round_trips": round(runner.provider_ms, 1)},
               "rows": rows}
    recorder.finalize(status=status, error=error, local_ms=run.local_ms, elapsed_ms=elapsed,
                      budget=budget.summary())
    (out / "experiment_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
    print(f"{mode} status={status} calls={summary['calls']} groups={json.dumps(summary['groups'], ensure_ascii=False)}")
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
