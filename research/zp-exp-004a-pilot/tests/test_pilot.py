#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot regression tests (stdlib unittest)."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import pilot  # noqa: E402
from retrieval import BM25  # noqa: E402


class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = pilot.load_config(ROOT / "config.example.json")
        cls.tasks = pilot.load_json(ROOT / "tasks.json")
        cls.truth = pilot.load_json(ROOT / "tasks_truth.json")
        cls.expert = pilot.load_json(ROOT / "expert_memory.json")
        cls.nodes, cls.by_path = pilot.load_nodes()
        cls.bm25 = BM25.from_records(cls.nodes)

    def test_four_tasks_distinct_intents(self):
        self.assertEqual(len(self.tasks), 4)
        self.assertEqual(len({t["intent"] for t in self.tasks}), 4)

    def test_tasks_do_not_expose_truth(self):
        blob = json.dumps(self.tasks, ensure_ascii=False)
        for entry in self.truth.values():
            for path in entry["acceptable_paths"]:
                self.assertNotIn(path, blob, "truth path leaked into model-visible tasks")

    def test_rewrite_prompt_identical_for_g1_g2(self):
        for t in self.tasks:
            self.assertEqual(pilot.rewrite_prompt(t["intent"]), pilot.rewrite_prompt(t["intent"]))

    def test_decision_prompt_same_for_same_candidates(self):
        t = self.tasks[0]
        view = [pilot.candidate_view(self.nodes[i]) for _, i in
                pilot.retrieve(self.bm25, self.nodes, t["intent"])]
        self.assertEqual(pilot.decide_prompt(t["intent"], view), pilot.decide_prompt(t["intent"], view))
        self.assertLessEqual(len(view), pilot.K)

    def test_candidate_cap(self):
        for t in self.tasks:
            self.assertLessEqual(len(pilot.retrieve(self.bm25, self.nodes, t["intent"])), pilot.K)

    def test_expert_memory_within_1024_and_category_only(self):
        raw = len(json.dumps(self.expert, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(raw, 1024)
        for key, value in self.expert.items():
            self.assertIsInstance(value, list)
            for module in value:
                self.assertIsInstance(module, str)
                self.assertNotIn("步骤", module)
                self.assertNotIn("答案", module)
                self.assertNotIn("click", module.lower())

    def test_route_fallback_on_unknown_category(self):
        pool, fallback = pilot.route("NoSuchCategory", self.expert, self.nodes)
        self.assertTrue(fallback)
        self.assertEqual(pool, [])

    def test_parse_json_fallbacks(self):
        self.assertEqual(pilot.parse_json("")[0], None)
        self.assertEqual(pilot.parse_json("no json here")[0], None)
        self.assertEqual(pilot.parse_json("```json\n{\"id\": null}\n```")[0], {"id": None})

    def test_budget_rejects_over_cap(self):
        limits = pilot.Limits(max_calls=20, max_input_bytes=16384, max_output_per_call=64,
                              max_total_output=1024, max_seconds=900.0, max_retries=0)
        pricing = pilot.Pricing(currency="CNY", max_estimated_cost="0.01",
                                uncached_input_per_million="2.40", output_per_million="9.60",
                                input_token_ceiling=16384,
                                valid_from_utc="2026-12-12T00:00:00Z",
                                valid_until_utc="2026-12-13T00:00:00Z")
        budget = pilot.BudgetController(limits, pricing, live=False)
        with self.assertRaises(pilot.BudgetStop):
            budget.reserve(400, 64, 30.0)

    def test_no_retry_and_call_cap_config(self):
        self.assertEqual(self.cfg["limits"].max_retries, 0)
        self.assertLessEqual(self.cfg["limits"].max_calls, 20)

    def test_price_window_covers_now(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        self.assertTrue(self.cfg["pricing"].valid_for(now, self.cfg["timeout_seconds"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
