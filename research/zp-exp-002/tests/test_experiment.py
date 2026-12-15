import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from representations import views as v
from scripts import measure as m


def node(path, role, *, name="", states=(), actions=None, **other):
    return {"path": path, "role": role, "name": name, "states": list(states),
            "actions": actions, **other}


class RepresentationTests(unittest.TestCase):
    def setUp(self):
        self.tree = {"app": "fixture", "records": [
            node("0", "application", name="Fixture"),
            node("0.0", "filler"),
            node("0.0.0", "menu item", name="新建(N)", states=("visible", "showing", "enabled"),
                 actions=["Press:Ctrl+N", "<?>"]),
            node("0.0.1", "menu item", name="新建(N)", states=(), actions=["Press:Ctrl+N"]),
            node("0.1", "text", name="notes", actions=[], interfaces=["Action", "Text"],
                 text={"chars": 5, "snippet": "notes"}),
            node("0.2", "separator"),
        ]}
        self.dbus = [{"action": "file_new", "text": "新建(&N)", "shortcut": "Ctrl+N", "enabled": False}]

    def test_distinguishes_unknown_empty_false_and_error(self):
        cases = (
            (v.MISSING, "missing"), (None, "null"), ([], "empty"), ("", "empty"),
            (False, "false"), (0, "present"), (["<err:TypeError>"], "error"),
            ({"chars": 20, "snippet": "<text-error:AccessError>"}, "error"),
        )
        for value, expected in cases:
            with self.subTest(status=expected):
                self.assertEqual(m.field_status(value), expected)
        self.assertIs(v.flag({"states": ["<err:TypeError>"]}, "enabled"), v.MISSING)
        self.assertFalse(v.flag({"states": []}, "enabled"))
        self.assertFalse(m.match(False, 0))

    def test_visible_retains_ancestors_but_not_hidden_siblings(self):
        view = v.Evidence(v.visible(self.tree))
        self.assertEqual(set(view.nodes), {"0", "0.0", "0.0.0"})
        self.assertEqual(view.fact("atspi", "0.0.0", "parent"), "0.0")
        self.assertIs(view.fact("atspi", "0.0.1", "state.enabled"), v.MISSING)

    def test_semantic_keeps_identity_and_shortens_empty_containers(self):
        view = v.Evidence(v.semantic(self.tree))
        self.assertEqual(view.fact("atspi", "0.0.0", "parent"), "0")
        self.assertFalse(view.fact("atspi", "0.0.1", "state.enabled"))
        self.assertNotIn("0.0", view.nodes)
        self.assertEqual(view.fact("atspi", "0.1", "text.snippet"), "notes")

    def test_action_catalog_keeps_distinct_targets_and_disabled_state(self):
        data = v.action_oriented(self.tree)
        self.assertEqual([op["target"] for op in data["operations"]], ["0.0.0", "0.0.1"])
        view = v.Evidence(data)
        self.assertEqual(view.fact("atspi", "0.0.1", "action.0"), "Press:Ctrl+N")
        self.assertFalse(view.fact("atspi", "0.0.1", "state.enabled"))
        self.assertIs(view.fact("atspi", "0.0.0", "action.1"), v.MISSING)
        self.assertIs(view.fact("atspi", "0.1", "action.0"), v.MISSING)

    def test_fusion_preserves_uncertain_candidates_and_source_states(self):
        data = v.fused(self.tree, self.dbus)
        self.assertEqual(len(data["candidates"]), 2)
        for candidate in data["candidates"]:
            self.assertEqual(candidate["state"], "unverified")
            self.assertEqual(candidate["basis"], ["label", "binding"])
            self.assertEqual(candidate["label_candidates"], 2)
        view = v.Evidence(data)
        self.assertFalse(view.fact("dbus", "file_new", "enabled"))
        self.assertTrue(view.fact("atspi", "0.0.0", "state.enabled"))

    def test_query_can_widen_without_losing_initial_matches(self):
        small = v.nodes_of(v.task_aware(self.tree, "新建", 1))
        wide = v.nodes_of(v.task_aware(self.tree, "新建", 2))
        self.assertLess(small.keys(), wide.keys())
        self.assertEqual(v.task_aware(self.tree, "unmatched", 1)["records"], [])

    def test_benchmark_distinguishes_partial_missing_and_raw_insufficient(self):
        questions = [
            {"id": "Q1", "category": "test", "stratum": "atspi"},
            {"id": "Q2", "category": "test", "stratum": "atspi"},
            {"id": "Q3", "category": "test", "stratum": "atspi"},
        ]
        refs = {
            "Q1": {"evidence": [["atspi", "0.0.0", "state.enabled", True],
                               ["atspi", "0.0.1", "state.enabled", False]]},
            "Q2": {"evidence": [["atspi", "0.0.1", "state.enabled", False]]},
            "Q3": {"unavailable": [["atspi", "0.0.0", "z_order"]]},
        }
        rows = m.benchmark(questions, refs, v.Evidence(self.tree), {},
                           {"B1": v.Evidence(v.visible(self.tree))}, {q["id"]: {} for q in questions})
        self.assertEqual([row["views"]["B1"]["status"] for row in rows],
                         ["partial", "missing", "raw_insufficient"])

    def test_dynamic_lookup_requires_unique_captured_record(self):
        fields = {"windows": [{"role": "dialog"}, {"role": "dialog"}], "active_frame": None}
        self.assertIs(m.lookup(fields, ["windows", {"role": "dialog"}, "role"]), v.MISSING)
        self.assertIsNone(m.lookup(fields, ["active_frame"]))


if __name__ == "__main__":
    unittest.main()
