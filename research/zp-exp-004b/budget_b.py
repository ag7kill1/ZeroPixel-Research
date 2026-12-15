#!/usr/bin/env python3
"""Per-request conservative budget for ZP-EXP-004B.

The shared BudgetController reserves `pricing.input_token_ceiling` for every call, which
is far too coarse here: the D0 full-tree call is ~118 KB while D1 calls are ~1 KB.
This wrapper keeps the same accounting contract but reserves each call using its own
serialized request size as the token bound (UTF-8 bytes >= tokens), which is a
conservative per-request bound rather than a bytes-as-measured-tokens claim.
"""
import time
from dataclasses import dataclass, field
from decimal import Decimal

from llm_experiment.budget import BudgetStop, _money, decimal_string


@dataclass
class Reservation:
    attempt: int
    max_tokens: int
    bound_tokens: int
    estimated_cost: Decimal
    timeout: float


class BudgetB:
    def __init__(self, limits, pricing, *, live=False, monotonic=time.monotonic):
        if live and pricing is None:
            raise ValueError("live calls require confirmed pricing")
        self.limits = limits
        self.pricing = pricing
        self.live = live
        self.attempts = 0
        self.output = 0
        self.estimated_cost = Decimal(0)
        self.unknown_reserved = Decimal(0)
        self.cost_unknown = False
        self.halted = None
        self._pending = None
        self._monotonic = monotonic
        self._start = monotonic()

    def reserve(self, request_bytes, max_tokens, timeout):
        if self.halted:
            raise BudgetStop(self.halted)
        if self._pending:
            raise BudgetStop("attempt_already_in_flight")
        if self.attempts >= self.limits.max_calls:
            raise BudgetStop("call_budget")
        if request_bytes > self.limits.max_input_bytes:
            raise BudgetStop("input_bytes_budget")
        if max_tokens > self.limits.max_output_per_call or self.output + max_tokens > self.limits.max_total_output:
            raise BudgetStop("output_budget")
        remaining = self.limits.max_seconds - (self._monotonic() - self._start)
        if remaining <= 0:
            raise BudgetStop("time_budget")
        call_timeout = min(timeout, remaining)
        estimate = None
        if self.pricing:
            now = time.time()
            if not self.pricing.valid_for(__import__("datetime").datetime.fromtimestamp(now, __import__("datetime").timezone.utc), call_timeout):
                raise BudgetStop("price_window")
            estimate = self.pricing.estimate(request_bytes, max_tokens)  # tokens <= bytes
            if self.estimated_cost + estimate > self.pricing.cap:
                raise BudgetStop("cost_budget")
        self.attempts += 1
        self._pending = Reservation(self.attempts, max_tokens, request_bytes, estimate, call_timeout)
        return self._pending

    def settle(self, reservation, result, usage, *, model_requested):
        if self._pending is not reservation:
            raise ValueError("unknown reservation")
        self._pending = None
        settled = None
        if usage.accountable and (not self.live or result.model == model_requested):
            self.output += usage.completion_tokens
            if self.pricing:
                hits = usage.prompt_cache_hit_tokens or 0
                settled = self.pricing.estimate(usage.prompt_tokens, usage.completion_tokens, hits)
                self.estimated_cost += settled
                if self.live and usage.prompt_tokens > reservation.bound_tokens:
                    self.halted = "reservation_exceeded"
        elif result.known_unbilled and result.error and not self.live:
            settled = Decimal(0)
        else:
            self.cost_unknown = True
            self.halted = self.halted or "unknown_cost"
        if result.status in (400, 401, 402, 403, 404, 422):
            self.halted = self.halted or f"http_{result.status}"
        if self.output > self.limits.max_total_output:
            self.halted = self.halted or "output_limit_exceeded"
        return {"reserved": decimal_string(reservation.estimated_cost),
                "estimated": decimal_string(settled), "billing_state": "estimated" if settled is not None else "known_unbilled",
                "possibly_charged": self.live}

    def summary(self):
        return {"currency": self.pricing.currency if self.pricing else None,
                "estimated_known_cost": decimal_string(self.estimated_cost) if self.pricing else None,
                "unsettled_reservation": decimal_string(self.unknown_reserved),
                "cost_unknown": self.cost_unknown, "halted": self.halted,
                "attempts": self.attempts,
                "platform_budget_declared": self.pricing.platform_budget if self.pricing else None}
