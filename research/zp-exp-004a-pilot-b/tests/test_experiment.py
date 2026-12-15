#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot-B regression tests (stdlib unittest)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import ddp  # noqa: E402
import experiment  # noqa: E402
from retriever_v2 import RetrievalConfig, WeightedIndex  # noqa: E402


def node(path, name, role="menu item", desc=""):
    return {"path": path, "role": role, "name": name, "description": desc,
            "states": ["enabled"], "actions": [], "text": None, "extents": [0, 0, 1, 1]}


class DDPTests(unittest.TestCase):
    def setUp(self):
        self.state = ddp.State("T01", "B2", {"a": {"id": "a"}}, 5, 3, 2)

    def test_unknown_action_rejected(self):
        self.assertEqual(ddp.validate({"action": "click"}, self.state, None)[1], "unknown_action")

    def test_select_requires_observed_id(self):
        self.assertEqual(ddp.validate({"action": "select", "id": "zzz"}, self.state, None)[1],
                         "unobserved_id")
        self.assertEqual(ddp.validate({"action": "select", "id": "a"}, self.state, None)[0]["id"], "a")

    def test_duplicate_expand_rejected(self):
        self.state.expanded.add("a")
        self.assertEqual(ddp.validate({"action": "expand", "id": "a"}, self.state, None)[1],
                         "duplicate_expand")

    def test_search_shape_and_duplicates(self):
        self.assertEqual(ddp.validate({"action": "search", "query": "x"}, self.state, None)[1],
                         "bad_query_shape")
        self.assertEqual(ddp.validate({"action": "search", "query": []}, self.state, None)[1],
                         "bad_query_shape")
        self.assertEqual(ddp.validate({"action": "search", "query": ["词"] * 4}, self.state, None)[1],
                         "bad_query_shape")
        self.assertEqual(ddp.validate({"action": "search", "query": ["很长" * 20]}, self.state, None)[1],
                         "bad_query_term")
        self.state.searched.add(("查找",))
        self.assertEqual(ddp.validate({"action": "search", "query": ["查找"]}, self.state, None)[1],
                         "duplicate_search")

    def test_abstain_ok(self):
        self.assertEqual(ddp.validate({"action": "abstain"}, self.state, None)[0]["action"], "abstain")


class RetrieverTests(unittest.TestCase):
    def test_per_term_union_beats_concatenation(self):
        recs = [node("0", "查找"), node("1", "撤销"), node("2", "完全无关")]
        idx = WeightedIndex(recs, RetrievalConfig())
        top = {recs[i]["path"] for _, i in idx.search(["查找", "撤销"], 5)}
        self.assertEqual(top, {"0", "1"})

    def test_name_weight_beats_description(self):
        recs = [node("0", "无关", desc="保存"), node("1", "保存", desc="")]
        high = WeightedIndex(recs, RetrievalConfig(name_weight=4.0, desc_weight=0.5))
        low = WeightedIndex(recs, RetrievalConfig(name_weight=0.5, desc_weight=4.0))
        self.assertEqual(high.search(["保存"], 1)[0][1], 1)
        self.assertEqual(low.search(["保存"], 1)[0][1], 0)


class PlanTests(unittest.TestCase):
    def test_plan_order_and_counts(self):
        cfg = experiment.load_config(ROOT / "config.example.json")
        tasks = experiment.load_json(ROOT / "tasks.json")
        records, by_path, children = experiment.load_tree()
        index = WeightedIndex(records, RetrievalConfig(**experiment.load_json(ROOT / "retrieval_config.json")))
        plan = experiment.planning_texts(cfg, tasks, index, by_path, children)
        kinds = [k for k, _ in plan]
        self.assertEqual(kinds.count("rewrite"), 4)
        self.assertEqual(kinds.count("decide"), 20)  # B0 4 + B1 4 + B2 3*4
        self.assertEqual(len(plan), 24)
        self.assertTrue(all(t for _, t in plan))

    def test_mock_matches_plan_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "mock"
            rc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "experiment.py"), "mock",
                 "--config", str(ROOT / "config.example.json"), "--output", str(out)],
                capture_output=True, text=True)
            self.assertEqual(rc.returncode, 0, rc.stderr[-800:])
            summary = json.load(open(out / "experiment_summary.json", encoding="utf-8"))
            self.assertEqual(summary["status"], "completed")
            self.assertEqual(summary["calls"], 24)

    def test_abort_keeps_logs_and_marks_incomplete(self):
        cfg = json.load(open(ROOT / "config.example.json", encoding="utf-8"))
        cfg["limits"]["max_calls"] = 2
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cfg.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            out = Path(tmp) / "abort"
            rc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "experiment.py"), "mock",
                 "--config", str(cfg_path), "--output", str(out)],
                capture_output=True, text=True)
            self.assertNotEqual(rc.returncode, 0)
            self.assertTrue((out / "events.jsonl").exists())
            summary = json.load(open(out / "experiment_summary.json", encoding="utf-8"))
            self.assertEqual(summary["status"], "incomplete")
            self.assertTrue(summary["error"])
            self.assertLessEqual(summary["calls"], 2)


class ScoringTests(unittest.TestCase):
    def test_parent_menu_is_intermediate_not_success(self):
        truth = {"T08": {"acceptable_paths": ["0.0.10.3.0.0.0"]}}
        chosen = "0.0.10.3"
        intermediate = bool(chosen) and any(p.startswith(chosen + ".") for p in
                                            truth["T08"]["acceptable_paths"]) and chosen not in truth["T08"]["acceptable_paths"]
        self.assertTrue(intermediate)
        self.assertFalse(chosen in truth["T08"]["acceptable_paths"])

    def test_tasks_file_has_no_truth(self):
        blob = (ROOT / "tasks.json").read_text(encoding="utf-8")
        truth = json.load(open(ROOT / "tasks_truth.json", encoding="utf-8"))
        for entry in truth.values():
            for p in entry["acceptable_paths"]:
                self.assertNotIn(p, blob)


if __name__ == "__main__":
    unittest.main(verbosity=2)
