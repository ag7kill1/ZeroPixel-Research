#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot-C regression tests (stdlib unittest)."""
import json, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import ddp_c  # noqa: E402
import experiment  # noqa: E402


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.observed = {"a": {"id": "a", "role": "menu item", "actions": ["Press"], "children": 0},
                         "c": {"id": "c", "role": "popup menu", "actions": [], "children": 3}}
        self.s = ddp_c.State("T01", "C1", self.observed)

    def test_c1_requires_sufficiency(self):
        self.assertEqual(ddp_c.validate({"action": "abstain"}, self.s, "C1")[1], "bad_sufficiency")
        ok, err = ddp_c.validate({"action": "abstain", "sufficiency": "insufficient",
                                  "missing_information": "x"}, self.s, "C1")
        self.assertIsNone(err)

    def test_c0_does_not_require_sufficiency(self):
        self.assertIsNone(ddp_c.validate({"action": "abstain"}, self.s, "C0")[1])

    def test_duplicate_search_against_initial_terms(self):
        s = ddp_c.State("T01", "C1", self.observed, initial_terms=[["查找", "搜索"]])
        self.assertEqual(ddp_c.validate({"action": "search", "query": ["搜索", "查找"],
                                         "sufficiency": "insufficient"}, s, "C1")[1],
                         "duplicate_search")

    def test_container_classification(self):
        self.assertEqual(ddp_c.classify(self.observed["c"]), "container")
        self.assertEqual(ddp_c.classify(self.observed["a"]), "actionable")
        # a menu item with children but with an action is navigation, not a pure container
        self.assertEqual(ddp_c.classify({"role": "menu item", "actions": ["Show Menu"],
                                         "children": 5}), "actionable")


class EngineTests(unittest.TestCase):
    def _run(self, group, texts, observed, initial_terms=()):
        records = [{"path": "a", "role": "menu item", "name": "保存", "description": "",
                    "states": ["enabled"], "actions": ["Press"], "children": 0}]
        Idx = type("Idx", (), {"records": records, "search": lambda self, q, k: []})
        state = ddp_c.State("T01", group, observed, initial_terms=initial_terms)
        session = type("S", (), {"messages": [], "append": lambda self, r, c: self.messages.append({"role": r, "content": c})})()
        it = iter(texts)
        out = ddp_c.run(session, state, Idx(), {"a": records[0]}, {}, session.append,
                        lambda s, st: (None, next(it)))
        return state, session, out

    def test_assistant_messages_are_kept(self):
        state, session, _ = self._run("C0", ['{"action":"abstain"}'],
                                      {"a": {"id": "a", "role": "menu item", "actions": ["Press"], "children": 0}})
        roles = [m["role"] for m in session.messages]
        self.assertIn("assistant", roles)
        self.assertEqual(state.outcome, "abstain")

    def test_c2_rejects_container_then_allows_retry(self):
        observed = {"c": {"id": "c", "role": "popup menu", "actions": [], "children": 2},
                    "a": {"id": "a", "role": "menu item", "actions": ["Press"], "children": 0}}
        texts = ['{"action":"select","id":"c","sufficiency":"uncertain","missing_information":""}',
                 '{"action":"select","id":"a","sufficiency":"sufficient","missing_information":""}']
        state, session, _ = self._run("C2", texts, observed)
        self.assertEqual(state.rejections, 1)
        self.assertEqual(state.chosen, "a")
        self.assertEqual(state.outcome, "select")

    def test_bad_json_is_invalid(self):
        state, _, _ = self._run("C0", ["not json"], {"a": {"id": "a", "role": "menu item",
                                                          "actions": ["Press"], "children": 0}})
        self.assertTrue(state.outcome.startswith("invalid_decision"))


class PipelineTests(unittest.TestCase):
    def test_weight_scan_runs_and_flags_contamination(self):
        r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "weight_scan.py")],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        data = json.load(open(ROOT / "results" / "weight_scan.json", encoding="utf-8"))
        self.assertTrue(data["contaminated"])
        self.assertIn("4.0/2.0", data["clean_excluding_four"])

    def test_dry_run_serializes_and_fits_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dry"
            r = subprocess.run([sys.executable, "-B", str(ROOT / "experiment.py"), "dry-run",
                                "--config", str(ROOT / "config.example.json"),
                                "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            plan = json.load(open(out / "plan.json", encoding="utf-8"))
            self.assertEqual(plan["units"], 72)
            self.assertGreater(plan["calls"], 72)
            self.assertLessEqual(plan["max_request_bytes"], plan["max_input_bytes_limit"])
            extra = [row for row in plan["rows"] if row["extra"] > 0]
            self.assertTrue(extra, "dry-run must cover the expand path")

    def test_abort_marks_incomplete_and_keeps_logs(self):
        cfg = json.load(open(ROOT / "config.example.json", encoding="utf-8"))
        cfg["limits"]["max_calls"] = 3
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "c.json"; p.write_text(json.dumps(cfg), encoding="utf-8")
            out = Path(tmp) / "abort"
            r = subprocess.run([sys.executable, "-B", str(ROOT / "experiment.py"), "mock",
                                "--config", str(p), "--output", str(out)],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue((out / "events.jsonl").exists())
            s = json.load(open(out / "experiment_summary.json", encoding="utf-8"))
            self.assertEqual(s["status"], "incomplete")

    def test_prompts_have_no_truth_or_env_label(self):
        envs = json.load(open(ROOT / "envs.json", encoding="utf-8"))
        truth = json.load(open(ROOT / "tasks_truth.json", encoding="utf-8"))
        blob = json.dumps(envs, ensure_ascii=False)
        for t in truth.values():
            for p in t["acceptable_paths"]:
                # envs intentionally contain the entry for E0; only the label/class must be absent
                self.assertNotIn("sufficient", blob)
                self.assertNotIn("distractor", blob)


if __name__ == "__main__":
    unittest.main(verbosity=2)
