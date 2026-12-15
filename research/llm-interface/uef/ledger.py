"""Private append-only evidence and a narrow, reproducible public projection."""
import json
import os
from decimal import Decimal
from pathlib import Path

from llm_experiment.usage import UsageRecorder
from .common import canonical, digest, read, save

COUNTS = ("prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens",
          "prompt_cache_miss_tokens", "reasoning_tokens")


class EventLedger(UsageRecorder):
    def __init__(self, directory, run_id, mode, manifest, prefix=None):
        self.context = {}
        super().__init__(directory, run_id, mode, payload_policy="none")
        if prefix:
            # Resume into a fresh directory, retaining the exact normalized event prefix.
            with self._path.open("xb") as stream:
                for e in prefix:
                    stream.write(canonical(e) + b"\n")
                    if e["event"] == "attempt_finished":
                        self._attempts.append(e)
            self.event("resumed", parent=digest(prefix))
        else:
            self.event("plan", manifest=manifest.sha, planned=len(manifest.data["spec"]["units"]))

    def event(self, event, **fields):
        super().event(event, **self.context, **fields)
        # A request may be billable as soon as send starts.
        if event in ("attempt_started", "attempt_finished", "unit_finished", "run_finished"):
            with self._path.open("ab") as f:
                os.fsync(f.fileno())

    def close(self, status, error, elapsed, budget, provider_ms):
        self.context = {}
        self.event("balance", **budget.summary())
        self.finalize(status=status, error=error, local_ms=max(0, elapsed - provider_ms),
                      elapsed_ms=elapsed, budget=budget.summary())
        events = records(self.directory)
        save(self.directory / "seal.json", {"events": digest(events), "count": len(events)})


def records(directory, recover=False):
    raw = (Path(directory) / "events.jsonl").read_bytes()
    if not raw.endswith(b"\n"):
        if not recover:
            raise ValueError("torn event")
        raw = raw.rpartition(b"\n")[0]
    return [json.loads(line) for line in raw.splitlines()]


def accounting(attempts, pending):
    tokens = {}
    for key in COUNTS:
        values = [e[key] for e in attempts if e.get(key) is not None]
        tokens[key] = {"reported_sum": sum(values) if values else None, "reported": len(values)}
    known = Decimal(0)
    outstanding = sum((Decimal(e["reserved_cost"]) for e in pending), Decimal(0))
    uncertain = bool(pending)
    for e in attempts:
        charge = e["accounting"]
        if charge["estimated"] is None:
            uncertain = True
            outstanding += Decimal(charge["reserved"])
        else:
            known += Decimal(charge["estimated"])
    return dict(attempts=len(attempts) + len(pending), finished_attempts=len(attempts),
                tokens=tokens, known_subtotal=str(known),
                estimated_total=None if uncertain else str(known),
                reserved=str(outstanding), cost_unknown=uncertain)


def public_events(events):
    """Never forward free-form IDs, text, query terms, raw usage or provider metadata."""
    for n, event in enumerate(events, 1):
        row = {"seq": n, "event": event["event"]}
        for k in ("run_id", "unit", "task_id", "group_id", "session_id", "chosen", "rewrite"):
            if event.get(k) is not None:
                row[k] = digest([events[0]["run_id"], k, event[k]])
        for k in ("step", "attempt", "retry", "purpose", "request_sha256", "request_bytes",
                  "response_bytes", "provider_round_trip_ms", "http_status", "reserved_cost",
                  "action", "outcome", "count", "bytes", "sufficiency", "reason", "source",
                  "parent", "snapshot", "seed_supported", "revision", *COUNTS):
            if k in event:
                row[k] = event[k]
        if "ids" in event:
            row["ids"] = [digest([events[0]["run_id"], "chosen", key]) for key in event["ids"]]
        if event.get("target"):
            row["target"] = digest([events[0]["run_id"], "chosen", event["target"]])
        if "accounting" in event:
            row["accounting"] = {k: event["accounting"][k] for k in ("estimated", "reserved")}
        yield row


def replay(manifest, directory, recover=False):
    directory = Path(directory)
    sealed = (directory / "seal.json").exists()
    events = records(directory, recover and not sealed)
    if not events or events[0]["event"] != "plan" or events[0]["manifest"] != manifest.sha:
        raise ValueError("wrong manifest")
    if sealed:
        if read(directory / "seal.json") != {"events": digest(events), "count": len(events)}:
            raise ValueError("ledger hash mismatch")
        if events[-1]["event"] != "run_finished":
            raise ValueError("unclosed ledger")
    elif not recover:
        raise ValueError("unsealed run, use explicit recovery on a stopped run")
    spec = manifest.data["spec"]
    plan = {u["id"]: u for u in spec["units"]}
    order = list(plan)
    opened, finished, pending, attempts = set(), {}, {}, []
    balance = None
    seen = {}
    initial = {}
    for e in events:
        if e["run_id"] != events[0]["run_id"] or e["mode"] != events[0]["mode"]:
            raise ValueError("mixed runs")
        kind, uid = e["event"], e.get("unit")
        if kind == "unit_started":
            if (uid not in plan or uid in opened or len(opened) != len(finished)
                    or uid != order[len(opened)] or e["task_id"] != plan[uid]["task"]
                    or e["group_id"] != plan[uid]["group"]):
                raise ValueError("unexpected unit")
            opened.add(uid)
            seen[uid] = set()
        if uid is not None and (uid not in opened or uid in finished):
            raise ValueError("event outside unit")
        if kind == "observation":
            seen[uid].update(e["ids"])
            initial.setdefault(uid, set(seen[uid]))
        elif kind == "attempt_started":
            if (pending or e["attempt"] != len(attempts) + 1 or e["task_id"] != plan[uid]["task"]
                    or e["step"] > plan[uid]["steps"]):
                raise ValueError("invalid attempt order")
            pending[e["attempt"]] = e
        elif kind == "attempt_finished":
            first = pending.pop(e["attempt"])
            if any(first[k] != e[k] for k in ("unit", "step", "purpose", "session_id", "task_id")):
                raise ValueError("broken attempt link")
            attempts.append(e)
        elif kind == "unit_finished":
            if pending:
                raise ValueError("unsettled unit")
            if e.get("chosen") is not None and e["chosen"] not in seen[uid]:
                raise ValueError("unobserved choice")
            finished[uid] = e
        elif kind == "balance":
            balance = e
    money = accounting(attempts, list(pending.values()))
    if sealed and (not balance or money["attempts"] != balance["attempts"]
                   or Decimal(money["reserved"]) != Decimal(balance["unsettled_reservation"])
                   or Decimal(money["known_subtotal"]) != Decimal(balance["estimated_known_cost"])):
        raise ValueError("budget ledger mismatch")
    by_group = {}
    for group in sorted({u["group"] for u in plan.values()}):
        def consumed(e):
            u = plan[e["unit"]]
            if e["purpose"] == "rewrite":
                return any(x["group"] == group and x.get("rewrite") == u["rewrite"] for x in plan.values())
            return group == u["group"]
        by_group[group] = accounting(list(filter(consumed, attempts)), list(filter(consumed, pending.values())))
    complete = (sealed and events[-1]["status"] == "completed" and not balance["halted"]
                and not money["cost_unknown"] and len(finished) == len(plan))
    return dict(events=events, ledger=digest(events), complete=complete, money=money,
                opened=opened, finished=finished, initial=initial, seen=seen,
                error=events[-1].get("error") if sealed else "interrupted", standalone=by_group)


def export(manifest, directory, output, recover=False):
    data = replay(manifest, directory, recover)
    public = list(public_events(data["events"]))
    save(output, dict(version="uef-0.1", mode=data["events"][0]["mode"], manifest=manifest.sha,
                      planned=len(manifest.data["spec"]["units"]), finished=len(data["finished"]),
                      currency=manifest.data["spec"]["pricing"]["currency"], error=data["error"],
                      ledger=data["ledger"], events=public, events_sha256=digest(public),
                      complete=data["complete"], usage=data["money"]))
