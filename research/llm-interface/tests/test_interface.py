import argparse
import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run as cli
from llm_experiment.adapter import (
    DEEPSEEK_BASE, DEEPSEEK_ENDPOINT, ChatCompletionsAdapter, DeepSeekAdapter, HTTPReply,
    HTTPSTransport, MockTransport, Options, Result, TransportError, endpoint_for, json_bytes,
)
from llm_experiment.budget import BudgetController, BudgetStop, Limits, Pricing
from llm_experiment.runner import ExperimentRunner, PublicTask, SMOKE_TASK, validate_smoke
from llm_experiment.session import Memory, SessionManager
from llm_experiment.usage import SMOKE_PROMPT, Usage, UsageRecorder

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
MESSAGES = [{"role": "user", "content": SMOKE_PROMPT}]


def pricing(**changes):
    return replace(Pricing("USD", "1", "10", "20", 1000, "2030-01-01T00:00:00Z",
                           "2030-01-02T00:00:00Z", "2"), **changes)


def reply_with(**fields):
    body = json.loads(cli.mock_reply("deepseek-flash").body)
    body.update(fields)
    return HTTPReply(200, json_bytes(body), "request-fixture")


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        connection_guard = patch.object(socket, "create_connection", side_effect=AssertionError("network disabled in tests"))
        connection_guard.start()
        self.addCleanup(connection_guard.stop)

    def run_mock(self, replies, *, limits=Limits(), options=Options(), quote=None, policy="safe_text",
                 task=SMOKE_TASK, validator=validate_smoke, folder="audit"):
        transport = MockTransport(replies)
        session = SessionManager("test-run").start("group-a", task.task_id)
        recorder = UsageRecorder(self.folder / folder, "test-run", "mock", policy)
        budget = BudgetController(limits, quote, utc=lambda: NOW)
        runner = ExperimentRunner(DeepSeekAdapter(DEEPSEEK_BASE, transport), budget, recorder, timeout=5)
        summary = runner.run_public_task(session, task, options, seed=12, validator=validator)
        log = (self.folder / folder / "events.jsonl").read_text(encoding="utf-8")
        rows = [json.loads(line) for line in log.splitlines()]
        return transport, summary, rows, log

    def test_mock_success_shape_and_usage_audit(self):
        transport, summary, rows, log = self.run_mock([cli.mock_reply("deepseek-flash")])
        endpoint, body, _ = transport.requests[0]
        self.assertEqual(endpoint, DEEPSEEK_ENDPOINT)
        self.assertEqual(json.loads(body), {
            "model": "deepseek-flash", "max_tokens": 32, "stream": False,
            "thinking": {"type": "disabled"}, "messages": MESSAGES,
        })
        event = next(row for row in rows if row["event"] == "attempt_finished")
        self.assertEqual(event["request_bytes"], len(body))
        self.assertEqual(event["response_bytes"], len(cli.mock_reply("deepseek-flash").body))
        self.assertEqual(event["request_id"], "synthetic-request")
        self.assertEqual(event["system_fingerprint"], "fp_mock")
        self.assertEqual(event["model_version"], "mock-v1")
        self.assertEqual(event["purpose"], "smoke")
        self.assertEqual(event["prompt_cache_hit_tokens"], 0)
        self.assertEqual(event["prompt_cache_miss_tokens"], 10)
        self.assertFalse(event["accounting"]["possibly_charged"])
        self.assertEqual(summary["status"], "protocol_passed")
        self.assertEqual(summary["tokens"]["total_tokens"]["reported_sum"], 13)
        self.assertTrue(all(row["mode"] == "mock" for row in rows))
        self.assertIn(SMOKE_PROMPT, log)

    def test_provider_parameter_capabilities_and_text_only(self):
        transport = MockTransport([])
        deepseek = DeepSeekAdapter(DEEPSEEK_BASE, transport)
        self.assertNotIn("seed", deepseek.prepare(MESSAGES, Options(seed=58)).params)
        generic = ChatCompletionsAdapter("https://example.invalid/v1", transport)
        generic.supports_seed = True
        pkt = generic.prepare(MESSAGES, Options(model="another", thinking=None, seed=58))
        self.assertEqual(pkt.endpoint, "https://example.invalid/v1/chat/completions")
        self.assertEqual(pkt.params["seed"], 58)
        self.assertFalse(generic.supports_tools)
        with self.assertRaises(ValueError):
            deepseek.prepare([{"role": "user", "content": [{"type": "image_url"}]}], Options())
        with self.assertRaises(ValueError):
            deepseek.prepare(MESSAGES, Options(thinking=True, temperature=0))

    def test_missing_usage_stops_and_remains_null(self):
        transport, summary, rows, _ = self.run_mock(
            [reply_with(usage=None), cli.mock_reply("deepseek-flash")],
            limits=Limits(max_calls=2, max_retries=1), quote=pricing(),
        )
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(summary["error"], "unknown_cost")
        self.assertIsNone(summary["tokens"]["total_tokens"]["reported_sum"])
        self.assertEqual(summary["billing_estimate"]["unsettled_reservation"], "0.01064")
        event = next(row for row in rows if row["event"] == "attempt_finished")
        self.assertIsNone(event["provider_usage"])
        self.assertIsNone(event["reasoning_tokens"])

    def test_cache_and_reasoning_are_accounted_without_double_counting(self):
        usage = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13,
                 "prompt_tokens_details": {"cached_tokens": 4}, "completion_tokens_details": {"reasoning_tokens": 2}}
        _, summary, rows, _ = self.run_mock([reply_with(usage=usage)], quote=pricing())
        self.assertEqual(summary["tokens"]["completion_tokens"]["reported_sum"], 3)
        self.assertEqual(summary["tokens"]["reasoning_tokens"]["reported_sum"], 2)
        self.assertEqual(summary["tokens"]["total_tokens"]["reported_sum"], 13)
        self.assertEqual(summary["billing_estimate"]["estimated_known_cost"], "0.000128")
        event = next(row for row in rows if row["event"] == "attempt_finished")
        self.assertIsNone(event["prompt_cache_miss_tokens"])
        self.assertEqual(event["provider_usage"], usage)

    def test_inconsistent_cache_uses_uncached_rate(self):
        usage = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13,
                 "prompt_cache_hit_tokens": 6, "prompt_cache_miss_tokens": 10}
        _, summary, _, _ = self.run_mock([reply_with(usage=usage)], quote=pricing())
        self.assertEqual(summary["billing_estimate"]["estimated_known_cost"], "0.00016")

    def test_terminal_http_failures_never_retry(self):
        for status in (400, 401, 402, 403, 422):
            with self.subTest(status=status):
                transport, summary, rows, _ = self.run_mock(
                    [HTTPReply(status, b"{}", known_unbilled=True)],
                    limits=Limits(max_calls=3, max_retries=2), folder=str(status),
                )
                self.assertEqual(len(transport.requests), 1)
                self.assertEqual(summary["error"], f"http_{status}")
                self.assertEqual(rows[-2]["status"], "failed")

    def test_explicit_retry_counts_every_known_mock_attempt(self):
        transport, summary, rows, _ = self.run_mock([
            HTTPReply(429, b"{}", known_unbilled=True), HTTPReply(503, b"{}", known_unbilled=True),
            cli.mock_reply("deepseek-flash"),
        ], limits=Limits(max_calls=3, max_retries=2), quote=pricing())
        attempts = [row for row in rows if row["event"] == "attempt_finished"]
        self.assertEqual([row["http_status"] for row in attempts], [429, 503, 200])
        self.assertEqual([row["retry"] for row in attempts], [0, 1, 2])
        self.assertEqual(len(transport.requests), 3)
        self.assertEqual(summary["status"], "protocol_passed")
        self.assertTrue(all(row["accounting"]["reserved"] == "0.01064" for row in attempts))
        self.assertEqual(summary["tokens"]["total_tokens"]["reported_attempts"], 1)

    def test_transient_with_unknown_billing_never_retries(self):
        for index, reply in enumerate((HTTPReply(429, b"{}"), HTTPReply(503, b"{}"), TransportError("timeout"),
                                       TransportError("connection_failed"))):
            with self.subTest(reply=reply):
                transport, summary, rows, _ = self.run_mock(
                    [reply, cli.mock_reply("deepseek-flash")], limits=Limits(max_calls=2, max_retries=1),
                    folder=str(index),
                )
                self.assertEqual(len(transport.requests), 1)
                self.assertTrue(summary["billing_estimate"]["cost_unknown"])
                self.assertEqual(summary["billing_estimate"]["halted"], "unknown_cost")
                self.assertEqual(sum(row["event"] == "attempt_started" for row in rows), 1)

    def test_invalid_json_and_unexpected_tool_call_are_protocol_failures(self):
        for index, (reply, expected) in enumerate((
            (HTTPReply(200, b"{invalid"), "invalid_json"),
            (reply_with(choices=[{"message": {"content": "", "tool_calls": [{}]},
                                  "finish_reason": "tool_calls"}]), "unexpected_tool_call"),
        )):
            _, summary, _, _ = self.run_mock([reply], folder=str(index))
            self.assertEqual(summary["status"], "failed")
            self.assertEqual(summary["error"], expected)

    def test_budget_aborts_without_transport(self):
        for index, (limits, quote, code) in enumerate((
            (Limits(max_input_bytes=10), None, "input_bytes_budget"),
            (Limits(max_output_per_call=8), None, "output_budget"),
            (Limits(max_total_output=8), None, "output_budget"),
            (Limits(), pricing(max_estimated_cost="0.001"), "cost_budget"),
            (Limits(), pricing(platform_budget="0.001"), "cost_budget"),
            (Limits(), pricing(valid_until_utc="2030-01-01T00:00:01Z"), "price_window"),
        )):
            transport, summary, rows, _ = self.run_mock([], limits=limits, quote=quote, folder=str(index))
            self.assertFalse(transport.requests)
            self.assertEqual(summary["status"], "aborted")
            self.assertEqual(summary["error"], code)
            self.assertTrue(any(row["event"] == "task_finished" for row in rows))

    def test_call_output_and_time_budgets_apply_across_attempts(self):
        live_usage = Usage.from_provider({"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13})
        for limits, code in ((Limits(), "call_budget"), (Limits(max_calls=2), "output_budget")):
            controller = BudgetController(limits)
            held = controller.reserve(100, 32, 1)
            controller.settle(held, Result(model="deepseek-flash"), live_usage, model_requested="deepseek-flash")
            with self.assertRaisesRegex(BudgetStop, code):
                controller.reserve(100, 32, 1)
        clock = [0]
        controller = BudgetController(Limits(max_seconds=3), monotonic=lambda: clock[0])
        clock[0] = 2
        held = controller.reserve(100, 32, 20)
        self.assertEqual(held.timeout, 1)
        clock[0] = 3
        controller.settle(held, Result(model="deepseek-flash"), live_usage, model_requested="deepseek-flash")
        with self.assertRaisesRegex(BudgetStop, "time_budget"):
            controller.reserve(100, 32, 20)

    def test_live_timeout_and_unpriced_actual_model_keep_reservation(self):
        for result, raw in ((Result(error="timeout"), None), (Result(model="unconfirmed-alias"), {
            "prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13,
        })):
            controller = BudgetController(Limits(), pricing(), live=True, utc=lambda: NOW)
            held = controller.reserve(100, 32, 5)
            accounting = controller.settle(held, result, Usage.from_provider(raw), model_requested="deepseek-flash")
            self.assertTrue(accounting["possibly_charged"])
            self.assertEqual(accounting["billing_state"], "unknown")
            self.assertEqual(controller.summary()["unsettled_reservation"], "0.01064")
            with self.assertRaisesRegex(BudgetStop, "unknown_cost"):
                controller.reserve(100, 32, 5)

    def test_session_reset_and_explicit_memory_isolation(self):
        manager = SessionManager("test-run")
        a = manager.start("group-a", "task")
        a.append("user", "Private to A")
        a.inject(Memory("ordinary", "manual-observation", "v1", "A memory"))
        a.inject(Memory("expert", "frozen-reference", "v2", "A expert memory"))
        doc = json.loads(a.messages[0]["content"])["memory"]
        self.assertEqual((doc["source"], doc["version"]), ("manual-observation", "v1"))
        b = manager.start("group-b", "task")
        self.assertEqual(b.messages, [])
        self.assertEqual(manager.start("group-a", "another-task").messages, [])
        ident = a.session_id
        a.reset()
        self.assertEqual(a.messages, [])
        self.assertNotEqual(a.session_id, ident)

    def test_log_omits_nonfixture_payload_credentials_and_hidden_truth(self):
        private = "private-payload-for-test"
        hidden_truth = "never-sent-private-expected-value"
        task = PublicTask("unit", "中文 " + private, "public state")
        raw_usage = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13,
                     "api_key": "synthetic-credential-value", "debug_echo": private, "extra_count": 8}
        response = reply_with(choices=[{"message": {"content": private, "reasoning_content": hidden_truth},
                                       "finish_reason": "stop"}], usage=raw_usage)

        def validator(result):
            return None if result.text == hidden_truth else "independent_validator_failed"

        transport, summary, rows, log = self.run_mock([response], task=task, validator=validator)
        request = transport.requests[0][1]
        self.assertNotIn(hidden_truth, request.decode("utf-8"))
        self.assertGreater(len(request), len(request.decode("utf-8")))
        self.assertNotIn(hidden_truth, log)
        self.assertNotIn(private, log)
        self.assertNotIn("synthetic-credential-value", log)
        self.assertNotIn("Authorization", log)
        self.assertEqual(summary["status"], "failed")
        event = next(row for row in rows if row["event"] == "attempt_finished")
        self.assertEqual(event["provider_usage"]["extra_count"], 8)

    def test_payload_none_excludes_even_known_synthetic_text(self):
        _, _, _, log = self.run_mock([cli.mock_reply("deepseek-flash")], policy="none")
        self.assertNotIn("ZeroPixel Online", log)

    def test_cli_dry_run_and_smoke_never_read_provider_key(self):
        with patch.object(cli.os.environ, "get", wraps=cli.os.environ.get) as env, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(cli.main(["--output", str(self.folder / "dry")]), 0)
            self.assertEqual(cli.main(["smoke", "--output", str(self.folder / "mock")]), 0)
        self.assertFalse(any(call.args and call.args[0] == "DEEPSEEK_API_KEY" for call in env.call_args_list))
        for name, status in (("dry", "dry_run"), ("mock", "protocol_passed")):
            summary = json.loads((self.folder / name / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], status)

    def test_cli_live_authorization_and_smoke_limits(self):
        config = cli.Config.read(ROOT / "config.example.json")
        args = argparse.Namespace(command="smoke", live=True, confirm_live=True, approve_endpoint=DEEPSEEK_ENDPOINT)
        with patch.object(cli.os.environ, "get", side_effect=AssertionError("unexpected credential lookup")):
            for arg, setup in (
                (replace_namespace(args, confirm_live=False), config),
                (replace_namespace(args, approve_endpoint="https://other.invalid/chat/completions"), config),
                (args, config),
                (args, replace(config, pricing=pricing(), options=Options(max_tokens=33))),
                (args, replace(config, pricing=pricing(), limits=Limits(max_calls=2))),
            ):
                with self.assertRaises(ValueError):
                    cli.select_transport(arg, setup)

    def test_https_guard_redirect_and_transport_deadline(self):
        for url in ("http://example.invalid", "https://user@example.invalid", "https://example.invalid/?key=sensitive"):
            with self.assertRaises(ValueError):
                endpoint_for(url)
        with self.assertRaises(ValueError):
            HTTPSTransport(DEEPSEEK_ENDPOINT, approved_endpoint=DEEPSEEK_ENDPOINT, confirmed=False,
                           api_key="synthetic-test-credential")
        real_protocol = HTTPSTransport(DEEPSEEK_ENDPOINT, approved_endpoint=DEEPSEEK_ENDPOINT,
                                      confirmed=True, api_key="synthetic-test-credential")
        with self.assertRaisesRegex(TransportError, "endpoint_not_approved"):
            real_protocol.send("https://other.invalid/chat/completions", b"{}", 0.01)
        handlers = [handler for handler in real_protocol._opener.handlers if hasattr(handler, "redirect_request")]
        self.assertEqual(len(handlers), 1)
        self.assertIsNone(handlers[0].redirect_request(None, None, 302, "", {}, "https://other.invalid"))
        finish = threading.Event()
        try:
            with patch.object(real_protocol, "_exchange", side_effect=lambda *_: finish.wait(1)):
                with self.assertRaisesRegex(TransportError, "timeout"):
                    real_protocol.send(DEEPSEEK_ENDPOINT, b"{}", 0.01)
        finally:
            finish.set()

    def test_https_serialization_through_a_fake_opener(self):
        transport = HTTPSTransport(DEEPSEEK_ENDPOINT, approved_endpoint=DEEPSEEK_ENDPOINT, confirmed=True,
                                   api_key="synthetic-test-credential")
        fixture = cli.mock_reply("deepseek-flash")
        response = io.BytesIO(fixture.body)
        response.getcode = lambda: 200
        response.headers = {"x-request-id": fixture.request_id}
        adapter = DeepSeekAdapter(DEEPSEEK_BASE, transport)
        prepared = adapter.prepare(MESSAGES, Options())
        with patch.object(transport._opener, "open", return_value=response) as stub:
            result = adapter.send(prepared, 2)
        request = stub.call_args.args[0]
        self.assertEqual(request.full_url, DEEPSEEK_ENDPOINT)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, prepared.body)
        self.assertEqual(request.get_header("Authorization"), "Bearer synthetic-test-credential")
        self.assertEqual(result.status, 200)
        self.assertEqual(result.request_id, fixture.request_id)
        self.assertEqual(result.usage["total_tokens"], 13)


def replace_namespace(namespace, **changes):
    return argparse.Namespace(**{**vars(namespace), **changes})


if __name__ == "__main__":
    unittest.main()
