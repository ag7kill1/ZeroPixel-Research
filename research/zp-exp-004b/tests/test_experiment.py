#!/usr/bin/env python3
"""ZP-EXP-004B regression tests."""
import json, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import experiment  # noqa: E402


class FrozenTests(unittest.TestCase):
    def test_task_shape(self):
        tasks = json.load(open(ROOT / "tasks.json", encoding="utf-8"))
        truth = json.load(open(ROOT / "tasks_truth.json", encoding="utf-8"))
        self.assertEqual(len(tasks), 12)
        neg = [t for t in tasks if truth[t["task_id"]]["kind"] == "negative"]
        self.assertEqual(len(neg), 2)
        for t in neg:
            self.assertEqual(truth[t["task_id"]]["acceptable_paths"], [])
        for t in tasks:
            if truth[t["task_id"]]["kind"] == "positive":
                self.assertTrue(truth[t["task_id"]]["acceptable_paths"])

    def test_no_truth_in_tasks(self):
        blob = (ROOT / "tasks.json").read_text(encoding="utf-8")
        truth = json.load(open(ROOT / "tasks_truth.json", encoding="utf-8"))
        for e in truth.values():
            for p in e["acceptable_paths"]:
                self.assertNotIn(p, blob)

    def test_split_semantics_recorded(self):
        s = json.load(open(ROOT / "split_semantics.json", encoding="utf-8"))
        self.assertEqual(s["view_split_horiz"]["orientation"], "stacked")
        self.assertEqual(s["view_split_vert"]["orientation"], "side_by_side")

    def test_n10_points_to_horizontal_split(self):
        truth = json.load(open(ROOT / "tasks_truth.json", encoding="utf-8"))
        nodes = {r["path"]: r for r in json.load(open(ROOT / "logs" / "tree_frozen.json",
                                                      encoding="utf-8"))["records"]}
        names = [nodes[p]["name"] for p in truth["N10"]["acceptable_paths"]]
        self.assertTrue(any("水平拆分" in n for n in names), names)


class PipelineTests(unittest.TestCase):
    def test_dry_run_full_tree_fits_and_dominates(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dry"
            r = subprocess.run([sys.executable, "-B", str(ROOT / "experiment.py"), "dry-run",
                                "--config", str(ROOT / "config.example.json"), "--output", str(out)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-600:])
            p = json.load(open(out / "plan.json", encoding="utf-8"))
            self.assertEqual(p["units"], 48)
            self.assertTrue(p["fits_input_limit"])
            self.assertGreater(p["bytes_by_group"]["D0"]["max"],
                               10 * p["bytes_by_group"]["D1"]["max"])

    def test_mock_completes_within_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "mock"
            r = subprocess.run([sys.executable, "-B", str(ROOT / "experiment.py"), "mock",
                                "--config", str(ROOT / "config.example.json"), "--output", str(out)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-600:])
            s = json.load(open(out / "experiment_summary.json", encoding="utf-8"))
            self.assertEqual(s["status"], "completed")
            self.assertLessEqual(s["calls"], 84)

    def test_budget_estimate_within_cap(self):
        p = json.load(open(ROOT / "results" / "budget_precheck.json", encoding="utf-8")) \
            if (ROOT / "results" / "budget_precheck.json").exists() else None
        if p:
            self.assertLessEqual(p["total_estimated_cny"], 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
