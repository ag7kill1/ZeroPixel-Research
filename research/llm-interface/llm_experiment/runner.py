"""Audited attempts and an independent synthetic smoke validator."""

import hashlib
import time
from dataclasses import asdict, dataclass

from .adapter import Result, json_bytes
from .budget import BudgetStop, decimal_string
from .usage import SMOKE_PROMPT, SMOKE_TEXT, Usage, safe_id


@dataclass(frozen=True)
class PublicTask:
    task_id: str
    intent: str
    initial_state: str | None = None
    allowed_tools: tuple[str, ...] = ()

    def begin(self, session, limits):
        if session.task_id != self.task_id or not isinstance(self.intent, str):
            raise ValueError("Expected public text for this task")
        if self.allowed_tools:
            raise ValueError("The text-only runner has no enabled tools")
        if self.initial_state is not None:
            if not isinstance(self.initial_state, str):
                raise ValueError("Initial observation must be text")
            public = {"initial_state": self.initial_state, "allowed_tools": [], "budget": asdict(limits)}
            session.append("system", json_bytes(public).decode("utf-8"))
        session.append("user", self.intent)


SMOKE_TASK = PublicTask("text-smoke", SMOKE_PROMPT)


def validate_smoke(result):
    if result.finish_reason != "stop":
        return "unexpected_finish_reason"
    if result.text is None or result.text.strip() != SMOKE_TEXT:
        return "unexpected_smoke_text"
    return None


class ExperimentRunner:
    def __init__(self, adapter, budget, recorder, *, timeout):
        if adapter.live != budget.live or adapter.live != (recorder.mode == "live"):
            raise ValueError("Adapter, budget and recorder modes must agree")
        self.adapter = adapter
        self.budget = budget
        self.recorder = recorder
        self.timeout = timeout
        self.provider_ms = 0.0

    def call(self, session, options, *, purpose, simulate=False):
        if simulate and (self.adapter.live or self.recorder.mode != "dry-run"):
            raise ValueError("Simulation is offline only")
        if self.recorder.mode == "dry-run" and not simulate:
            raise BudgetStop("dry_run")
        if session.run_id != self.recorder.run_id or not safe_id(purpose):
            raise ValueError("Call must have an explicit purpose and belong to this run")
        messages = session.messages
        prepared = self.adapter.prepare(messages, options)
        is_synthetic = messages == [{"role": "user", "content": SMOKE_PROMPT}]
        for retry in range(self.budget.limits.max_retries + 1):
            reservation = self.budget.reserve(len(prepared.body), options.max_tokens, self.timeout)
            context = {
                **session.identifiers, "purpose": purpose, "attempt": reservation.attempt, "retry": retry,
                "provider": self.adapter.provider,
            }
            self.recorder.event(
                "attempt_started", **context, request_bytes=len(prepared.body),
                request_sha256=hashlib.sha256(prepared.body).hexdigest(),
                reserved_cost=decimal_string(reservation.estimated_cost),
                timeout_seconds=reservation.timeout,
            )
            attempt_start = time.monotonic()
            try:
                result = self.adapter.send(prepared, reservation.timeout)
            except KeyboardInterrupt:
                result = Result(error="interrupted", elapsed_ms=1000 * (time.monotonic() - attempt_start))
            except Exception:
                result = Result(error="adapter_failure", elapsed_ms=1000 * (time.monotonic() - attempt_start))
            self.provider_ms += result.elapsed_ms
            usage = Usage.from_provider(result.usage)
            accounting = self.budget.settle(reservation, result, usage, model_requested=options.model)
            self.recorder.record_attempt(context, prepared, result, usage, accounting, synthetic_prompt=is_synthetic)
            if self.budget.halted or not result.may_retry or retry == self.budget.limits.max_retries:
                return result

    def run_public_task(self, session, task, options, *, seed, validator):
        if type(seed) is not int:
            raise ValueError("Freeze an integer experiment seed")
        start = time.monotonic()
        # Construct the audit view from typed settings. Never log a caller's
        # configuration dict, which can contain credentials or task truth.
        frozen_config = {
            "endpoint_sha256": hashlib.sha256(self.adapter.endpoint.encode("utf-8")).hexdigest(),
            "options": {**asdict(options), "model": safe_id(options.model)}, "timeout_seconds": self.timeout,
            "experiment_seed": seed, "limits": asdict(self.budget.limits),
            "pricing": asdict(self.budget.pricing) if self.budget.pricing else None,
            "payload_policy": self.recorder.payload_policy,
        }
        config_hash = hashlib.sha256(json_bytes(frozen_config)).hexdigest()
        self.recorder.event("run_started", config_sha256=config_hash, config=frozen_config,
                            provider_cache_scope="provider_managed")
        self.recorder.event("task_started", **session.identifiers)
        status, error = "aborted", "runner_failure"
        try:
            task.begin(session, self.budget.limits)
            if self.recorder.mode == "dry-run":
                prepared = self.adapter.prepare(session.messages, options)
                if len(prepared.body) > self.budget.limits.max_input_bytes:
                    raise BudgetStop("input_bytes_budget")
                if options.max_tokens > min(self.budget.limits.max_output_per_call, self.budget.limits.max_total_output):
                    raise BudgetStop("output_budget")
                status, error = "dry_run", None
                self.recorder.event("request_preview", **session.identifiers, request_bytes=len(prepared.body),
                                    seed_sent=prepared.params.get("seed"))
            else:
                result = self.call(session, options, purpose="smoke")
                error = result.error or self.budget.halted or validator(result)
                if result.error == "interrupted":
                    status = "aborted"
                else:
                    status = "protocol_passed" if error is None else "failed"
        except BudgetStop as exc:
            error = str(exc)
        except KeyboardInterrupt:
            error = "interrupted"
        except ValueError:
            error = "invalid_configuration_or_request"
        finally:
            self.recorder.event("task_finished", **session.identifiers, status=status, error=error)
            elapsed_ms = 1000 * (time.monotonic() - start)
            summary = self.recorder.finalize(status=status, error=error, local_ms=max(0.0, elapsed_ms - self.provider_ms),
                                             elapsed_ms=elapsed_ms, budget=self.budget.summary())
        return summary
