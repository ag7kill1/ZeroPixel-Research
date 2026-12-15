import json
import socket
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from llm_experiment.adapter import DeepSeekAdapter, HTTPReply, MockTransport
from uef.common import canonical, digest, read
from uef.engine import DecisionEngine
from uef.evaluate import IndependentEvaluator
from uef.history import review, totals
from uef.ledger import export, records, replay
from uef.manifest import ExperimentManifest
from uef.observation import ObservationSource


class FakeLive(MockTransport):
    """Only tests the runtime's live flags. Never creates a network transport."""
    live = True


class UnifiedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec, self.truth, self.responses = [read(ROOT / "fixtures" / (s + ".json"))
                                                for s in ("spec", "truth", "responses")]
        self.units = self.spec["units"]
        guard = patch.object(socket, "create_connection", side_effect=AssertionError("network disabled"))
        guard.start()
        self.addCleanup(guard.stop)

    def freeze(self):
        return ExperimentManifest.freeze(self.spec, self.truth, self.responses)

    def execute(self, mode="mock", ok=True):
        self.manifest = self.freeze()
        self.folder = self.root / mode
        self.engine = DecisionEngine(self.manifest, mode, self.folder, responses=self.responses)
        self.assertEqual(self.engine.run(), ok)
        self.events = records(self.folder)
        return IndependentEvaluator().score(self.manifest, self.folder, self.truth)

    def answer(self, n, action):
        self.responses[n]["body"]["choices"][0]["message"]["content"] = (
            action if isinstance(action, str) else json.dumps(action))

    def test_history_reproduces_pinned_review(self):
        report = review()
        self.assertEqual(report, read(ROOT / "verification/history.json"))
        self.assertEqual((report["units"], report["calls"], report["tokens"]), (96, 153, 106043))
        self.assertEqual(report["estimated_cny"], "0.226314960")
        self.assertEqual(report["pilots"]["C"]["checks"]["C1_first_insufficient"], 13)

    def test_history_missing_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "unreported"):
            totals([{"prompt_tokens": ""}], {})

    def test_manifest_canonical_and_bound(self):
        m = self.freeze()
        path = self.root / "m"
        m.write(path)
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(m, ExperimentManifest.load(path))
        self.assertEqual(digest({"a": 1, "b": "存"}), digest({"b": "存", "a": 1}))
        with self.assertRaises(ValueError):
            canonical({"bad": float("nan")})
        path.write_bytes(path.read_bytes().replace(b'"n1"', b'"n8"'))
        with self.assertRaises(ValueError):
            ExperimentManifest.load(path)
        self.units.reverse()
        self.assertNotEqual(m.sha, self.freeze().sha)
        self.responses.reverse()
        with self.assertRaisesRegex(ValueError, "matching"):
            DecisionEngine(m, "mock", self.root / "wrong", responses=self.responses)
        with patch("uef.manifest.source_id", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "changed"):
                m.verify()

    def test_duplicate_plan_rejected(self):
        self.units.append(self.units[0])
        with self.assertRaises(ValueError):
            self.freeze()

    def test_denied_initial_rejected_before_model(self):
        self.spec["nodes"][0]["access"] = "denied"
        with self.assertRaisesRegex(ValueError, "unauthorized"):
            self.freeze()

    def test_resumption_without_rebilling_completed_units(self):
        reference = self.execute()
        stopped = self.root / "stopped"
        stopped.mkdir()
        end = next(i for i,e in enumerate(self.events) if e["event"] == "unit_finished")
        path = stopped / "events.jsonl"
        path.write_bytes(b"".join(canonical(e)+b"\n" for e in self.events[:end + 1]))
        before = path.read_bytes()
        target = self.root / "resumed"
        resumed = DecisionEngine(self.manifest, "mock", target, resume=stopped, responses=self.responses)
        self.assertTrue(resumed.run())
        self.assertEqual(len(resumed.runner.adapter._transport.requests), 3)
        result = IndependentEvaluator().score(self.manifest, target, self.truth)
        self.assertEqual(result["rows"], reference["rows"])
        self.assertEqual(result["usage"], reference["usage"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(read(target / "summary.json")["attempts_recorded"], 5)

    def test_authorization_and_capability(self):
        self.spec["nodes"].extend([
            dict(id="n4", parent="n0", name="秘密", access="denied"),
            dict(id="n5", parent="n0", name="秘密", access="unobservable"),
            dict(id="n6", name="导航", actions=["Show Menu:Alt+W"]),
            dict(id="n7", name="项目", actions=[]),
            dict(id="n8", parent="n2", name="其他")])
        source = ObservationSource(self.spec)
        loaded = {}
        self.assertEqual(source.lookup("n4", loaded), "denied")
        self.assertEqual(source.lookup("n5", loaded), "unobservable")
        self.assertEqual(source.lookup("n1", loaded), "deferred")
        self.assertEqual(source.search(["秘密"], 5, "missing"), ("global_fallback", []))
        with self.assertRaises(ValueError):
            source.observe("frozen", ["n4"], loaded)
        source.observe("frozen", ["n0"], loaded)
        source.expand("n0", loaded)
        self.assertEqual(set(loaded), {"n0", "n1"})
        self.assertEqual(source.lookup("n1", loaded), "loaded")
        self.assertEqual([source.view(key)["capability"] for key in ("n0","n1","n2","n6","n7")],
                         ["container","action_reported","unknown","navigation","no_action"])

    def test_all_modes_share_requests_and_usage(self):
        # Deliberately synthetic wide interval for the in-memory live-shaped transport.
        self.spec["pricing"]["valid_until_utc"] = "2099-01-01T00:00:00Z"
        expected = []
        for mode in ("dry-run", "mock"):
            report = self.execute(mode)
            self.assertEqual(report["groups"]["g1"]["correct"], 3)
            self.assertEqual(report["usage"]["finished_attempts"], 5)
            self.assertEqual(read(self.folder / "summary.json")["attempts_recorded"], 5)
            self.assertEqual(report["usage"]["tokens"]["total_tokens"]["reported_sum"], 260)
            self.assertIsNone(report["usage"]["tokens"]["reasoning_tokens"]["reported_sum"])
            expected.append([e["request_sha256"] for e in self.events if e["event"] == "attempt_started"])
        m = ExperimentManifest.freeze(self.spec, self.truth)
        transport = FakeLive(HTTPReply(200, canonical(r["body"])) for r in self.responses)
        adapter = DeepSeekAdapter(self.spec["base_url"], transport)
        d = self.root / "fake"
        self.assertTrue(DecisionEngine(m, "live", d, live_adapter=adapter).run())
        self.assertEqual(expected[0], expected[1])
        self.assertEqual(expected[0], [e["request_sha256"] for e in records(d)
                                       if e["event"] == "attempt_started"])
        messages = [json.loads(body)["messages"] for _, body, _ in transport.requests]
        self.assertEqual([len(m) for m in messages], [2,4,2,4,2])
        self.assertEqual(messages[1][-2]["role"], "assistant")
        self.assertNotIn("acceptable", str(messages))
        self.assertNotIn("n1", str(messages[0]))
        self.assertNotIn("n1", str(messages[2]))

    def test_expired_live_stops_before_send(self):
        adapter = DeepSeekAdapter(self.spec["base_url"], FakeLive([]))
        m = ExperimentManifest.freeze(self.spec, self.truth)
        d = self.root / "fake"
        self.assertFalse(DecisionEngine(m, "live", d, live_adapter=adapter).run())
        self.assertEqual(replay(m, d)["error"], "price_window")
        self.assertEqual(adapter._transport.requests, [])
        with self.assertRaises(ValueError):
            DecisionEngine(self.freeze(), "mock", d, responses=self.responses, live_adapter=adapter)

    def test_protocol_error_and_unobserved_selection(self):
        self.answer(0, {"action":"search", "query":"private"})
        self.answer(1, {"action":"select", "id":"n3"})
        self.answer(2, "not json")
        result = self.execute()
        self.assertTrue(result["complete"])
        self.assertEqual(result["outcomes"], {"bad_query_shape":1,"unobserved_id":1,"invalid_action":1})
        self.assertEqual(result["groups"]["g1"]["invalid"], 3)

    def test_budget_abort_keeps_denominator_and_events(self):
        self.spec["limits"]["max_calls"] = 1
        report = self.execute("dry-run", False)
        self.assertEqual(report["outcomes"], {"interrupted":1, "not_run":2})
        self.assertEqual(report["error"], "call_budget")
        self.assertEqual(report["usage"]["attempts"], 1)
        self.assertFalse(report["complete"])

    def test_final_settlement_halt(self):
        self.responses[-1]["body"]["usage"].update(completion_tokens=65, total_tokens=105)
        report = self.execute(ok=False)
        self.assertEqual(report["error"], "output_limit_exceeded")
        self.assertEqual(report["usage"]["finished_attempts"], 5)
        self.assertEqual(report["finished"], 2)
        self.assertFalse(report["complete"])

    def test_unknown_usage_preserves_reservation(self):
        del self.responses[0]["body"]["usage"]
        report = self.execute(ok=False)
        money = report["usage"]
        self.assertEqual(report["error"], "unknown_cost")
        self.assertIsNone(money["tokens"]["prompt_tokens"]["reported_sum"])
        self.assertIsNone(money["estimated_total"])
        self.assertIsNone(report["all_miss_estimate"])
        self.assertGreater(Decimal(money["reserved"]), 0)
        self.assertEqual(money["attempts"], 1)

    def test_keyboard_interrupt_seals_partial_run(self):
        with patch.object(MockTransport, "send", side_effect=KeyboardInterrupt):
            report = self.execute(ok=False)
        self.assertEqual(report["error"], "interrupted")
        self.assertTrue(report["usage"]["cost_unknown"])
        self.assertEqual(report["planned"], 3)

    def test_recovery_of_torn_ledger_does_not_resend(self):
        self.execute()
        d = self.root / "crash"
        d.mkdir()
        first = next(i for i,e in enumerate(self.events) if e["event"] == "attempt_started"
                     and e["attempt"] == 3)
        (d / "events.jsonl").write_bytes(b"".join(canonical(e)+b"\n" for e in self.events[:first+1])
                                         + b'{"event":')
        with self.assertRaises(ValueError):
            replay(self.manifest, d)
        with patch.object(MockTransport, "send", side_effect=AssertionError):
            report = IndependentEvaluator().score(self.manifest, d, self.truth, recover=True)
        self.assertEqual(report["outcomes"], {"select":1, "interrupted":1, "not_run":1})
        self.assertGreater(Decimal(report["usage"]["reserved"]), 0)
        self.assertIsNone(report["usage"]["estimated_total"])
        with self.assertRaisesRegex(ValueError, "boundary"):
            DecisionEngine(self.manifest, "mock", self.root / "unsafe",
                           resume=d, responses=self.responses)

    def test_replay_seal_truth_and_export(self):
        self.units[0]["intent"] = "private-intent"
        self.responses[0]["body"]["id"] = "private-reply"
        self.responses[0]["body"]["usage"]["other"] = 5555
        report = self.execute()
        out = self.root / "public.json"
        export(self.manifest, self.folder, out)
        self.assertNotIn("private", out.read_text())
        self.assertNotIn("other", out.read_text())
        self.assertEqual(read(out)["ledger"], report["ledger"])
        self.assertEqual(read(out)["usage"], report["usage"])
        with self.assertRaises(ValueError):
            IndependentEvaluator().score(self.manifest, self.folder, {})
        with (self.folder / "events.jsonl").open("ab") as f:
            f.write(b"{}\n")
        with self.assertRaisesRegex(ValueError, "hash"):
            replay(self.manifest, self.folder, recover=True)

    def test_shared_rewrite_is_billed_once(self):
        u = self.units[0]
        del u["initial"]
        u["rewrite"] = "rw1"
        self.units[:] = [u, dict(u, id="u4", group="g2")]
        self.answer(0, {"terms":["保存"]})
        for i in [1, 2]:
            self.answer(i, {"action":"select","id":"n1"})
        report = self.execute()
        self.assertEqual(report["usage"]["attempts"], 3)
        self.assertEqual([a["attempts"] for a in report["standalone"].values()], [2, 2])
        self.assertEqual(report["outcomes"], {"select":2})
        self.assertEqual(len({e["session_id"] for e in self.events
                              if e["event"] == "attempt_started"}), 3)
        boundary = next(i for i,e in enumerate(self.events) if e["event"] == "unit_finished")
        checkpoint = self.root / "prior"
        checkpoint.mkdir()
        (checkpoint / "events.jsonl").write_bytes(
            b"".join(canonical(e) + b"\n" for e in self.events[:boundary+1]))
        target = self.root / "resume"
        self.assertTrue(DecisionEngine(self.manifest, "mock", target,
                                       responses=self.responses, resume=checkpoint).run())
        self.assertEqual(replay(self.manifest, target)["money"], report["usage"])

    def test_initial_query_and_duplicate_expand(self):
        del self.units[0]["initial"]
        self.answer(0, {"action":"search","query":["保存"]})
        self.units[1].update(initial=["n0"], steps=3, extra=2)
        for n in (1,2):
            self.answer(n, {"action":"expand","id":"n0"})
        report = self.execute()
        self.assertEqual(report["outcomes"]["duplicate_search"], 1)
        self.assertEqual(report["outcomes"]["duplicate_expand"], 1)

    def test_container_rejection_counts_a_decision(self):
        self.answer(0, {"action":"select","id":"n0"})
        self.answer(1, {"action":"expand","id":"n0"})
        self.answer(2, {"action":"select","id":"n1"})
        self.units[:] = self.units[:1]
        report = self.execute()
        self.assertEqual(report["usage"]["attempts"], 3)
        self.assertEqual(report["groups"]["g1"]["correct"], 1)
        self.assertEqual(sum(e["event"] == "rejection" for e in self.events), 1)
