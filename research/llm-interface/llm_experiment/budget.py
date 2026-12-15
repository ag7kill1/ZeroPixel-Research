"""Per-attempt reservation with conservative user-supplied prices."""

import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

MILLION = Decimal(1_000_000)


def _money(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12})?", value):
        raise ValueError("Use a nonnegative decimal string for money")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Invalid monetary configuration") from exc


def _time(value):
    if not isinstance(value, str):
        raise ValueError("Use an explicit UTC price validity timestamp")
    try:
        parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise ValueError("Invalid price validity timestamp") from exc
    if parsed.utcoffset() != timedelta(0):
        raise ValueError("Price validity timestamps must use UTC")
    return parsed


def decimal_string(value):
    return None if value is None else format(value, "f")


@dataclass(frozen=True)
class Limits:
    max_calls: int = 1
    max_input_bytes: int = 8192
    max_output_per_call: int = 32
    max_total_output: int = 32
    max_seconds: float = 30.0
    max_retries: int = 0

    def __post_init__(self):
        for name in ("max_calls", "max_input_bytes", "max_output_per_call", "max_total_output"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")
        if type(self.max_seconds) not in (int, float) or not 0 < self.max_seconds <= 3600:
            raise ValueError("max_seconds must be in (0, 3600]")
        if type(self.max_retries) is not int or not 0 <= self.max_retries < self.max_calls:
            raise ValueError("max_retries must be nonnegative and below max_calls")


@dataclass(frozen=True)
class Pricing:
    currency: str
    max_estimated_cost: str
    uncached_input_per_million: str
    output_per_million: str
    input_token_ceiling: int
    valid_from_utc: str
    valid_until_utc: str
    cache_hit_input_per_million: str | None = None
    platform_budget: str | None = None

    def __post_init__(self):
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ValueError("Declare a three-letter pricing currency")
        if type(self.input_token_ceiling) is not int or not 0 < self.input_token_ceiling <= 100_000_000:
            raise ValueError("Declare the provider's positive input token ceiling")
        _money(self.max_estimated_cost)
        _money(self.uncached_input_per_million)
        _money(self.output_per_million)
        if self.cache_hit_input_per_million is not None and _money(self.cache_hit_input_per_million) > _money(
            self.uncached_input_per_million
        ):
            raise ValueError("The uncached rate must bound all input rates")
        if self.platform_budget is not None:
            _money(self.platform_budget)
        if _time(self.valid_from_utc) >= _time(self.valid_until_utc):
            raise ValueError("Price validity interval is empty")

    @property
    def cap(self):
        software = _money(self.max_estimated_cost)
        return min(software, _money(self.platform_budget)) if self.platform_budget is not None else software

    def valid_for(self, now, seconds):
        return _time(self.valid_from_utc) <= now and now + timedelta(seconds=seconds) <= _time(self.valid_until_utc)

    def estimate(self, prompt, completion, cache_hits=0):
        hit_rate = self.cache_hit_input_per_million
        uncached = _money(self.uncached_input_per_million)
        discount = uncached - _money(hit_rate) if hit_rate is not None else Decimal(0)
        return (prompt * uncached - cache_hits * discount + completion * _money(self.output_per_million)) / MILLION


class BudgetStop(RuntimeError):
    pass


@dataclass(frozen=True)
class Reservation:
    attempt: int
    max_tokens: int
    estimated_cost: Decimal | None
    timeout: float


class BudgetController:
    def __init__(self, limits, pricing=None, *, live=False, monotonic=time.monotonic,
                 utc=lambda: datetime.now(timezone.utc)):
        if live and pricing is None:
            raise ValueError("Live calls require confirmed pricing")
        self.limits = limits
        self.pricing = pricing
        self.live = live
        self._clock = monotonic
        self._utc = utc
        self._start = monotonic()
        self.attempts = 0
        self.output = 0
        self.estimated_cost = Decimal(0) if pricing else None
        self.unknown_reserved = Decimal(0) if pricing else None
        self.cost_unknown = False
        self.halted = None
        self._pending = None

    @property
    def elapsed(self):
        return self._clock() - self._start

    def reserve(self, request_bytes, max_tokens, timeout):
        if type(request_bytes) is not int or request_bytes < 1 or type(max_tokens) is not int or max_tokens < 1:
            raise ValueError("Request bytes and max tokens must be positive integers")
        if type(timeout) not in (float, int) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Timeout must be positive and finite")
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
        remaining = self.limits.max_seconds - self.elapsed
        if remaining <= 0:
            raise BudgetStop("time_budget")
        call_timeout = min(timeout, remaining)
        estimate = None
        if self.pricing:
            if not self.pricing.valid_for(self._utc(), call_timeout):
                raise BudgetStop("price_window")
            estimate = self.pricing.estimate(self.pricing.input_token_ceiling, max_tokens)
            if self.estimated_cost + estimate > self.pricing.cap:
                raise BudgetStop("cost_budget")
        self.attempts += 1
        self._pending = Reservation(self.attempts, max_tokens, estimate, call_timeout)
        return self._pending

    def settle(self, reservation, result, usage, *, model_requested):
        if self._pending is not reservation:
            raise ValueError("Unknown or already settled reservation")
        self._pending = None
        settled = None
        # The confirmed price is scoped to the requested model identifier.
        # Do not infer that a different returned identifier has the same price.
        if usage.accountable and (not self.live or result.model == model_requested):
            self.output += usage.completion_tokens
            if self.pricing:
                hits = usage.prompt_cache_hit_tokens
                misses = usage.prompt_cache_miss_tokens
                if (hits is None or hits > usage.prompt_tokens
                        or misses is not None and hits + misses != usage.prompt_tokens):
                    hits = 0
                settled = self.pricing.estimate(usage.prompt_tokens, usage.completion_tokens, hits)
                self.estimated_cost += settled
                if usage.prompt_tokens > self.pricing.input_token_ceiling or settled > reservation.estimated_cost:
                    self.halted = "reservation_exceeded"
            billing_state = "estimated" if settled is not None else "unpriced_mock"
        elif result.known_unbilled and result.error and not self.live:
            settled = Decimal(0) if self.pricing else None
            billing_state = "known_unbilled_mock"
        else:
            self.cost_unknown = True
            self.halted = "unknown_cost"
            if reservation.estimated_cost is not None:
                self.unknown_reserved += reservation.estimated_cost
            billing_state = "unknown"
        if usage.completion_tokens is not None and usage.completion_tokens > reservation.max_tokens:
            self.halted = self.halted or "output_limit_exceeded"
        if result.status in (400, 401, 402, 403, 404, 422):
            self.halted = self.halted or result.error
        if self.elapsed >= self.limits.max_seconds:
            self.halted = self.halted or "time_budget"
        return {
            "reserved": decimal_string(reservation.estimated_cost), "estimated": decimal_string(settled),
            "billing_state": billing_state, "possibly_charged": self.live,
        }

    def summary(self):
        outstanding = self.unknown_reserved
        if self._pending and self._pending.estimated_cost is not None:
            outstanding += self._pending.estimated_cost
        return {
            "currency": self.pricing.currency if self.pricing else None,
            "estimated_known_cost": decimal_string(self.estimated_cost),
            "unsettled_reservation": decimal_string(outstanding),
            "cost_unknown": self.cost_unknown or self._pending is not None,
            "halted": self.halted, "attempts": self.attempts,
            "platform_budget_declared": self.pricing.platform_budget if self.pricing else None,
        }
