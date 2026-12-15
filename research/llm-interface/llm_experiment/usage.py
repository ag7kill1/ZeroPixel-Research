"""Provider usage normalization and a deliberately narrow JSONL log policy."""

import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .adapter import LABEL, json_bytes

SMOKE_PROMPT = "Reply with exactly: ZeroPixel Online"
SMOKE_TEXT = "ZeroPixel Online"
_KEY = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_SENSITIVE_KEY = re.compile(
    r"api_?key|secret|password|authorization|credential|environment|header|cookie|email|phone|address|user_id"
)
_SECRET_VALUE = re.compile(r"(?:^|[:/])(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)|^eyJ", re.I)


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def safe_id(value):
    if isinstance(value, str) and LABEL.fullmatch(value) and not _SECRET_VALUE.search(value):
        return value
    return None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _object(value):
    return value if isinstance(value, dict) else {}


def _known(*values):
    return next((value for item in values if (value := _count(item)) is not None), None)


def _safe_usage(node, depth=0):
    # Limit arbitrary provider metadata to numeric/null counters under safe keys.
    # A provider's free text and opaque extensions can contain reflected data.
    if depth == 6:
        return {}
    fields = {}
    for key, value in node.items():
        if not isinstance(key, str) or not _KEY.fullmatch(key) or _SENSITIVE_KEY.search(key):
            continue
        if isinstance(value, dict):
            fields[key] = _safe_usage(value, depth + 1)
        elif value is None or type(value) in (bool, int) or type(value) is float and math.isfinite(value):
            fields[key] = value
    return fields


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    prompt_cache_hit_tokens: int | None = None
    prompt_cache_miss_tokens: int | None = None
    reasoning_tokens: int | None = None
    provider_usage: dict | None = None

    @classmethod
    def from_provider(cls, raw):
        data = _object(raw)
        prompt = _object(data.get("prompt_tokens_details"))
        completion = _object(data.get("completion_tokens_details"))
        return cls(
            _count(data.get("prompt_tokens")), _count(data.get("completion_tokens")),
            _count(data.get("total_tokens")),
            _known(data.get("prompt_cache_hit_tokens"), prompt.get("cached_tokens")),
            _count(data.get("prompt_cache_miss_tokens")),
            _known(completion.get("reasoning_tokens"), data.get("reasoning_tokens")),
            _safe_usage(data) if isinstance(raw, dict) else None,
        )

    @property
    def accountable(self):
        return (self.prompt_tokens is not None and self.completion_tokens is not None
                and self.total_tokens == self.prompt_tokens + self.completion_tokens)


class UsageRecorder:
    def __init__(self, directory, run_id, mode, payload_policy="safe_text"):
        if payload_policy not in ("none", "safe_text"):
            raise ValueError("Invalid payload policy")
        self.run_id = run_id
        self.mode = mode
        self.payload_policy = payload_policy
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self._path = self.directory / "events.jsonl"
        self._attempts = []

    def event(self, event, **fields):
        record = {"event": event, "at_utc": now_utc(), "run_id": self.run_id, "mode": self.mode, **fields}
        with self._path.open("ab") as file:
            file.write(json_bytes(record) + b"\n")

    def record_attempt(self, context, prepared, result, usage, accounting, *, synthetic_prompt=False):
        configured = prepared.params
        params = {key: configured[key] for key in ("max_tokens", "stream", "temperature", "seed", "thinking")
                  if key in configured}
        fields = {
            **context, "model_requested": safe_id(configured.get("model")), "params": params,
            "model_actual": safe_id(result.model), "model_version": safe_id(result.model_version),
            "system_fingerprint": safe_id(result.system_fingerprint), "request_id": safe_id(result.request_id),
            "response_id": safe_id(result.response_id), "http_status": result.status,
            "finish_reason": safe_id(result.finish_reason), "error": result.error,
            "request_bytes": len(prepared.body), "response_bytes": result.response_bytes,
            "response_complete": result.response_complete, "provider_round_trip_ms": round(result.elapsed_ms, 3),
            **asdict(usage), "accounting": accounting,
        }
        if self.payload_policy == "safe_text" and synthetic_prompt:
            fields["synthetic_prompt"] = SMOKE_PROMPT
            if isinstance(result.text, str) and result.text.strip() == SMOKE_TEXT:
                fields["synthetic_response"] = SMOKE_TEXT
        self.event("attempt_finished", **fields)
        self._attempts.append(fields)

    def finalize(self, *, status, error, local_ms, elapsed_ms, budget):
        tokens = {}
        for field in ("prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens",
                      "prompt_cache_miss_tokens", "reasoning_tokens"):
            values = [attempt[field] for attempt in self._attempts if attempt[field] is not None]
            tokens[field] = {"reported_sum": sum(values) if values else None, "reported_attempts": len(values)}
        summary = {
            "run_id": self.run_id, "mode": self.mode, "status": status, "error": error,
            "attempts_recorded": len(self._attempts), "tokens": tokens,
            "timing_ms": {"local": round(local_ms, 3), "end_to_end": round(elapsed_ms, 3),
                          "provider_round_trips": round(sum(a["provider_round_trip_ms"] for a in self._attempts), 3)},
            "billing_estimate": budget,
        }
        self.event("run_finished", status=status, error=error)
        (self.directory / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        return summary
