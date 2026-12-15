#!/usr/bin/env python3
"""Offline regression tests for the independent UEF auditor."""
import json, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import verify  # noqa: E402

PRICE = {"currency": "CNY", "uncached_input_per_million": "2.40",
         "output_per_million": "9.60", "cache_hit_input_per_million": "0.048"}


def case(tmp, *, events, units, truth, usage, rows=None, planned=None, torn=False):
    d = Path(tmp)
    manifest = {"spec": {"units": units, "pricing": PRICE}}
    plan = {"manifest": manifest, "sha256": verify.digest(manifest)}
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    raw = "\n".join(json.dumps(e) for e in events) + ("" if torn else "\n")
    (d / "events.jsonl").write_text(raw, encoding="utf-8")
    (d / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
    score = {"manifest": plan["sha256"], "ledger": verify.digest(events), "mode": "mock",
             "planned": planned if planned is not None else len(units), "usage": usage,
             "rows": rows or []}
    (d / "score.json").write_text(json.dumps(score), encoding="utf-8")
    return ["--plan", str(d / "plan.json"), "--events", str(d / "events.jsonl"),
            "--truth", str(d / "truth.json"), "--score", str(d / "score.json")]


def attempt(n, prompt=100, completion=10, hit=0, miss=None):
    miss = prompt if miss is None else miss
    return {"event": "attempt_finished", "attempt": n, "prompt_tokens": prompt,
            "completion_tokens": completion, "prompt_cache_hit_tokens": hit,
            "prompt_cache_miss_tokens": miss}


def usage(prompt_sum, completion_sum, hit, miss, attempts, reported=None):
    n = attempts if reported is None else reported
    return {"attempts": attempts, "cost_unknown": False,
            "tokens": {"prompt_tokens": {"reported": n, "reported_sum": prompt_sum},
                       "completion_tokens": {"reported": n, "reported_sum": completion_sum},
                       "prompt_cache_hit_tokens": {"reported": n, "reported_sum": hit},
                       "prompt_cache_miss_tokens": {"reported": n, "reported_sum": miss}}}


UNIT = {"id": "u1", "task": "t1", "group": "g1"}
UNIT_NEG = {"id": "u2", "task": "t2", "group": "g1"}
TRUTH = {"t1": {"acceptable": ["n1"]}, "t2": {"acceptable": []}}


class AuditorTests(unittest.TestCase):
    def test_uef_projection_is_checked_against_private_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [{"event": "attempt_started", "attempt": 1}, attempt(1),
                  {"event": "unit_finished", "unit": "u1", "outcome": "select", "chosen": "n1"}]
            for claimed, expected in ((True, 0), (False, 1)):
                args = case(tmp, events=ev, units=[UNIT], truth=TRUTH,
                            usage=usage(100, 10, 0, 100, 1),
                            rows=[{"unit": "u1", "outcome": "select", "chosen_ok": claimed}])
                self.assertEqual(verify.main(args), expected)

    def test_clean_run_passes_and_digest_is_object_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [{"event": "attempt_started", "attempt": 1}, attempt(1, 100, 10),
                  {"event": "unit_finished", "unit": "u1", "outcome": "select", "chosen": "n1"}]
            args = case(tmp, events=ev, units=[UNIT], truth=TRUTH,
                        usage=usage(100, 10, 0, 100, 1),
                        rows=[{"unit": "u1", "outcome": "select", "chosen": "n1", "correct_selection": True}])
            self.assertEqual(verify.main(args), 0)
            raw = Path(tmp, "events.jsonl").read_bytes()
            self.assertNotEqual(verify.digest(ev), __import__("hashlib").sha256(raw).hexdigest())

    def test_missing_usage_is_unknown_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = attempt(1); e.update(prompt_tokens=None, completion_tokens=None,
                                     prompt_cache_hit_tokens=None, prompt_cache_miss_tokens=None)
            ev = [{"event": "attempt_started", "attempt": 1}, e,
                  {"event": "unit_finished", "unit": "u1", "outcome": "select", "chosen": "n1"}]
            args = case(tmp, events=ev, units=[UNIT], truth=TRUTH,
                        usage=usage(None, None, None, None, 1, reported=0),
                        rows=[{"unit": "u1", "outcome": "select", "chosen": "n1", "correct_selection": True}])
            self.assertEqual(verify.main(args), 0)

    def test_cache_split_inconsistency_is_billed_as_full_miss(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [{"event": "attempt_started", "attempt": 1}, attempt(1, 100, 10, hit=40, miss=10),
                  {"event": "unit_finished", "unit": "u1", "outcome": "select", "chosen": "n1"}]
            args = case(tmp, events=ev, units=[UNIT], truth=TRUTH,
                        usage=usage(100, 10, 40, 10, 1),
                        rows=[{"unit": "u1", "outcome": "select", "chosen": "n1", "correct_selection": True}])
            self.assertEqual(verify.main(args), 0)

    def test_invalid_output_never_counts_as_correct_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [{"event": "attempt_started", "attempt": 1}, attempt(1),
                  {"event": "unit_finished", "unit": "u2", "outcome": "invalid_decision:bad_json"}]
            args = case(tmp, events=ev, units=[UNIT_NEG], truth=TRUTH,
                        usage=usage(100, 10, 0, 100, 1),
                        rows=[{"unit": "u2", "outcome": "invalid_decision:bad_json",
                               "correct_refusal": True}])
            self.assertEqual(verify.main(args), 1)

    def test_unpaired_attempt_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [{"event": "attempt_started", "attempt": 1}]
            args = case(tmp, events=ev, units=[UNIT], truth=TRUTH,
                        usage=usage(0, 0, 0, 0, 0))
            self.assertEqual(verify.main(args), 1)

    def test_torn_tail_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [attempt(1)]
            args = case(tmp, events=ev, units=[UNIT], truth=TRUTH,
                        usage=usage(100, 10, 0, 100, 1), torn=True)
            self.assertEqual(verify.main(args), 1)

    def test_planned_denominator_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = [{"event": "attempt_started", "attempt": 1}, attempt(1),
                  {"event": "unit_finished", "unit": "u1", "outcome": "select", "chosen": "n1"}]
            args = case(tmp, events=ev, units=[UNIT, UNIT_NEG], truth=TRUTH,
                        usage=usage(100, 10, 0, 100, 1), planned=1)
            self.assertEqual(verify.main(args), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
