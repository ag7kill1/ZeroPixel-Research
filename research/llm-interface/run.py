#!/usr/bin/env python3
"""ZeroPixel dry-run and single-call text smoke CLI."""

import argparse
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from llm_experiment.adapter import (
    DEEPSEEK_BASE, DeepSeekAdapter, HTTPReply, HTTPSTransport, MockTransport, Options, endpoint_for, json_bytes,
)
from llm_experiment.budget import BudgetController, Limits, Pricing
from llm_experiment.runner import ExperimentRunner, SMOKE_TASK, validate_smoke
from llm_experiment.session import SessionManager
from llm_experiment.usage import SMOKE_TEXT, UsageRecorder, safe_id


@dataclass(frozen=True)
class Config:
    base_url: str
    options: Options
    timeout_seconds: float
    seed: int
    limits: Limits
    pricing: Pricing | None
    payload_policy: str

    @classmethod
    def read(cls, path):
        raw = json.loads(path.read_text(encoding="utf-8"))
        keys = {"base_url", "options", "timeout_seconds", "seed", "limits", "pricing", "payload_policy"}
        if not isinstance(raw, dict) or raw.keys() - keys:
            raise ValueError("Unexpected configuration field")
        seed = raw.get("seed", 0)
        options = Options(**raw.get("options", {}), seed=seed)
        if safe_id(options.model) is None:
            raise ValueError("Invalid public model identifier")
        base_url = raw.get("base_url", DEEPSEEK_BASE)
        endpoint_for(base_url)
        timeout = raw.get("timeout_seconds", 20.0)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 3600:
            raise ValueError("timeout_seconds must be in (0, 3600]")
        if type(seed) is not int:
            raise ValueError("The frozen experiment seed must be an integer")
        policy = raw.get("payload_policy", "safe_text")
        if policy not in ("none", "safe_text"):
            raise ValueError("Invalid payload policy")
        pricing = raw.get("pricing")
        if pricing is not None:
            pricing = Pricing(**pricing)
        return cls(base_url, options, timeout, seed, Limits(**raw.get("limits", {})), pricing, policy)

def mock_reply(model):
    return HTTPReply(200, json_bytes({
        "id": "synthetic-completion", "model": model, "model_version": "mock-v1",
        "system_fingerprint": "fp_mock", "choices": [
            {"message": {"role": "assistant", "content": SMOKE_TEXT}, "finish_reason": "stop"},
        ],
        "usage": {
            "prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13,
            "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 10,
            "completion_tokens_details": {"reasoning_tokens": 0},
        },
    }), "synthetic-request")


def select_transport(args, config):
    if not args.live:
        if args.confirm_live or args.approve_endpoint is not None:
            raise ValueError("Live approval flags require --live")
        replies = [mock_reply(config.options.model)] if args.command == "smoke" else []
        return ("mock" if args.command == "smoke" else "dry-run"), MockTransport(replies)
    if args.command != "smoke" or not args.confirm_live:
        raise ValueError("Live is available only for an explicitly confirmed smoke")
    endpoint = endpoint_for(config.base_url)
    if args.approve_endpoint != endpoint:
        raise ValueError("Approve the exact HTTPS endpoint using --approve-endpoint")
    if config.pricing is None:
        raise ValueError("Set confirmed pricing and a cost cap before a live smoke")
    if (config.limits.max_calls != 1 or config.limits.max_retries != 0
            or max(config.options.max_tokens, config.limits.max_output_per_call, config.limits.max_total_output) > 32):
        raise ValueError("A live smoke permits one attempt and at most 32 output tokens")
    # No credential lookup on a dry-run, mock smoke, or rejected live request.
    return "live", HTTPSTransport(
        endpoint, approved_endpoint=args.approve_endpoint, confirmed=args.confirm_live,
        api_key=os.environ.get("DEEPSEEK_API_KEY"),
    )


def main(argv=None):
    default = Path(__file__).resolve().parent / "config.example.json"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=("dry-run", "smoke"), default="dry-run")
    parser.add_argument("--config", type=Path, default=default)
    parser.add_argument("--output", type=Path, required=True, help="New directory for the audit log")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-live", action="store_true", help="Confirm one live smoke and its configured price")
    parser.add_argument("--approve-endpoint", help="Exact approved chat completions HTTPS URL")
    args = parser.parse_args(argv)
    try:
        config = Config.read(args.config)
        mode, transport = select_transport(args, config)
    except (TypeError, OSError, ValueError):
        # Parsing and validation errors can include user-supplied text. Keep it
        # outside stdout and the audit trail.
        parser.error("Configuration or authorization rejected. Check the example and live prerequisites.")
    run_id = uuid4().hex
    session = SessionManager(run_id).start("smoke", SMOKE_TASK.task_id)
    try:
        log = UsageRecorder(args.output, run_id, mode, config.payload_policy)
    except OSError:
        parser.error("The output directory must be new and writable")
    budget = BudgetController(config.limits, config.pricing, live=mode == "live")
    runner = ExperimentRunner(DeepSeekAdapter(config.base_url, transport), budget, log,
                              timeout=config.timeout_seconds)
    summary = runner.run_public_task(session, SMOKE_TASK, config.options, seed=config.seed, validator=validate_smoke)
    print(f"{mode} {summary['status']} attempts={summary['attempts_recorded']}")
    return 0 if summary["status"] in ("dry_run", "protocol_passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
