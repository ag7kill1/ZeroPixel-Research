"""One serial state machine. Only the supplied transport can vary between modes."""
import json
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from llm_experiment.adapter import (DeepSeekAdapter, HTTPReply, MockTransport,
                                    ModelAdapter, Options, endpoint_for)
from llm_experiment.budget import BudgetController, BudgetStop, Limits, Pricing
from llm_experiment.runner import ExperimentRunner
from llm_experiment.session import SessionManager
from .common import canonical, digest
from .ledger import EventLedger, replay
from .manifest import revision
from .observation import ObservationSource

RULES = ('只输出一个 JSON 对象。选择已观察入口 {"action":"select","id":"..."}，'
         '只读检索 {"action":"search","query":["词"]}，展开 {"action":"expand","id":"..."}，'
         '或放弃 {"action":"abstain"}。检索词为 1 到 3 个不重复短词，每词至多 20 字。'
         '取证须有剩余次数，不得重复。')
ACTIONS = ("select", "search", "expand", "abstain")


def decode(text):
    try:
        value = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def terms(value):
    if (not isinstance(value, list) or not 1 <= len(value) <= 3
            or not all(isinstance(t, str) and 0 < len(t.strip()) <= 20 for t in value)):
        return None
    cleaned = tuple(sorted(t.strip() for t in value))
    return cleaned if len(set(cleaned)) == len(cleaned) else None


def budget_for(spec, live):
    # Never accept a test clock on the live path.
    kwargs = {}
    if not live:
        start = datetime.fromisoformat(spec["pricing"]["valid_from_utc"].replace("Z", "+00:00"))
        kwargs["utc"] = lambda: start
    return BudgetController(Limits(**spec["limits"]), Pricing(**spec["pricing"]), live=live, **kwargs)


def fixture_adapter(spec, responses):
    replies = [HTTPReply(item.get("status", 200), canonical(item["body"])) for item in responses]
    return DeepSeekAdapter(spec["base_url"], MockTransport(replies))


class DecisionEngine:
    def __init__(self, manifest, mode, output, *, responses=None,
                 live_adapter: ModelAdapter | None = None, resume=None):
        spec = manifest.verify()
        prefix = None
        self.offset = 0
        self.elapsed_before = 0
        self.rewrites = {}
        self.run_id = uuid4().hex
        if mode == "live":
            if (responses is not None or not live_adapter or not live_adapter.live
                    or manifest.data["fixture"] or resume is not None):
                raise ValueError("live requires a separately authorized adapter and no fixture")
            adapter = live_adapter
        elif mode in ("dry-run", "mock"):
            if live_adapter is not None or responses is None or digest(responses) != manifest.data["fixture"]:
                raise ValueError("offline requires matching responses")
            if resume is not None:
                previous = replay(manifest, resume, recover=True)
                prefix = previous["events"]
                money = previous["money"]
                if (prefix[0]["mode"] != mode or prefix[-1]["event"] != "unit_finished"
                        or money["cost_unknown"] or len(previous["finished"]) >= len(spec["units"])
                        or not (Path(resume) / "events.jsonl").read_bytes().endswith(b"\n")):
                    raise ValueError("resume needs a clean, settled offline unit boundary")
                self.run_id = prefix[0]["run_id"]
                self.offset = len(previous["finished"])
                self.elapsed_before = prefix[-1]["elapsed"]
                by_id = {u["id"]: u for u in spec["units"]}
                for e in prefix:
                    if e["event"] == "attempt_finished" and e["purpose"] == "rewrite":
                        ref = by_id[e["unit"]]["rewrite"]
                        answer = responses[e["attempt"] - 1]["body"]
                        if not e["error"] and e["finish_reason"] == "stop":
                            value = decode(answer["choices"][0]["message"]["content"])
                            self.rewrites[ref] = terms(value.get("terms"))
                        else:
                            self.rewrites[ref] = None
                responses = responses[money["attempts"]:]
            adapter = fixture_adapter(spec, responses)
        else:
            raise ValueError("unknown mode")
        if adapter.endpoint != endpoint_for(spec["base_url"]):
            raise ValueError("endpoint mismatch")
        self.options = Options(**spec["options"])
        self.source = ObservationSource(spec)
        self.budget = budget_for(spec, adapter.live)
        if prefix:
            self.budget.attempts = money["attempts"]
            self.budget.output = money["tokens"]["completion_tokens"]["reported_sum"]
            self.budget.estimated_cost = Decimal(money["known_subtotal"])
            remaining = self.budget.limits.max_seconds - self.elapsed_before
            if remaining <= 0:
                raise BudgetStop("time_budget")
            self.budget.limits = replace(self.budget.limits, max_seconds=remaining)
        self.spec = spec
        self.sessions = SessionManager(self.run_id)
        self.log = EventLedger(output, self.run_id, mode, manifest, prefix)
        self.log.event("runtime", revision=revision(), provider=adapter.provider,
                       seed_supported=getattr(adapter, "supports_seed", False))
        self.runner = ExperimentRunner(adapter, self.budget, self.log, timeout=spec["timeout_seconds"])
        if prefix:
            self.runner.provider_ms = sum(e["provider_round_trip_ms"] for e in prefix
                                          if e["event"] == "attempt_finished")

    def call(self, session, purpose):
        result = self.runner.call(session, self.options, purpose=purpose,
                                  simulate=self.log.mode == "dry-run")
        if result.error == "interrupted":
            raise KeyboardInterrupt
        if self.budget.halted:
            raise BudgetStop(self.budget.halted)
        if result.error:
            return None, "api_error"
        if result.finish_reason != "stop":
            return None, "truncated" if result.finish_reason == "length" else "finish_error"
        session.append("assistant", result.text)
        return decode(result.text), None

    def rewrite(self, u):
        ref = u["rewrite"]
        self.log.event("dependency", rewrite=ref)
        if ref not in self.rewrites:
            s = self.sessions.start("rewrite", u["task"])
            s.append("system", '只输出 {"terms":["词"]}，提供 1 到 3 个不重复短词，每词至多 20 字。')
            s.append("user", u["intent"])
            reply, error = self.call(s, "rewrite")
            self.rewrites[ref] = None if error else terms(reply.get("terms"))
            self.log.event("rewrite_result", rewrite=ref, valid=bool(self.rewrites[ref]))
        return self.rewrites[ref]

    def unit(self, u):
        loaded, searched, expanded = {}, set(), set()
        extra = u["extra"]
        if "initial" in u:
            source, keys = "frozen", u["initial"]
        else:
            query = self.rewrite(u) if "rewrite" in u else (u["intent"],)
            if not query:
                return "invalid_rewrite", None
            searched.add(query)
            source, keys = self.source.search(query, u["k"], u.get("module"))
        batch = self.source.observe(source, keys, loaded)
        session = self.sessions.start(u["group"], u["task"])
        instruction = RULES
        if u.get("report"):
            instruction += "同时提供 sufficiency，值为 sufficient、insufficient 或 uncertain。"
        session.append("system", instruction)
        message = {"intent": u["intent"]}
        for step in range(1, u["steps"] + 1):
            self.log.context["step"] = step
            remaining = u["steps"] - step
            if batch is not None:
                ids = [n["id"] for n in batch["nodes"]]
                self.log.event("observation", ids=ids, count=len(ids), bytes=batch["bytes"],
                               source=batch["source"], snapshot=batch["snapshot"])
                message["evidence"] = batch["nodes"]
            message["remaining"] = {"decisions": remaining + 1, "extra": min(extra, remaining)}
            session.append("user", canonical(message).decode())
            reply, error = self.call(session, "decide")
            if error:
                return error, None
            action = reply.get("action")
            report = reply.get("sufficiency")
            valid_report = report in ("sufficient", "insufficient", "uncertain")
            key = reply.get("id")
            self.log.event("proposal", action=action if action in ACTIONS else None,
                           target=key if isinstance(key, str) and key in loaded else None,
                           sufficiency=report if valid_report else None)
            if u.get("report") and not valid_report:
                return "bad_sufficiency", None
            if action not in ACTIONS:
                return "invalid_action", None
            if action in ("select", "expand") and (not isinstance(key, str) or key not in loaded):
                return "unobserved_id", None
            if action == "abstain":
                return "abstain", None
            if action == "select":
                if u.get("reject_containers") and loaded[key]["capability"] == "container":
                    self.log.event("rejection", reason="container")
                    message, batch = {"feedback": "容器不能作为终点"}, None
                    continue
                return "select", key
            if not extra or not remaining:
                return "extra_limit", None
            if action == "search":
                query = terms(reply.get("query"))
                if not query:
                    return "bad_query_shape", None
                if query in searched:
                    return "duplicate_search", None
                searched.add(query)
                source, keys = self.source.search(query, u["k"])
                batch = self.source.observe(source, keys, loaded)
            else:
                if key in expanded:
                    return "duplicate_expand", None
                expanded.add(key)
                batch = self.source.expand(key, loaded)
            extra -= 1
            self.log.event("acquired", action=action, count=len(batch["nodes"]))
            message = {"result": action}
        return "step_limit", None

    def run(self):
        error = None
        try:
            for u in self.spec["units"][self.offset:]:
                self.log.context = {"unit": u["id"], "step": 0}
                self.log.event("unit_started", task_id=u["task"], group_id=u["group"])
                outcome, chosen = self.unit(u)
                self.log.event("unit_finished", outcome=outcome, chosen=chosen,
                               elapsed=self.elapsed_before + self.budget.elapsed)
        except BudgetStop as exc:
            error = str(exc)
        except KeyboardInterrupt:
            error = "interrupted"
        except Exception:
            error = "engine_error"
            raise
        finally:
            balance = self.budget.summary()
            error = error or balance["halted"] or ("unsettled" if balance["cost_unknown"] else None)
            self.log.close("incomplete" if error else "completed", error,
                           (self.elapsed_before + self.budget.elapsed) * 1000, self.budget, self.runner.provider_ms)
        return error is None
