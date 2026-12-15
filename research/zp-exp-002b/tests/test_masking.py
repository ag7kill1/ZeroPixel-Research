import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import masking as m
import run
from text_model import Reply, run_trial


class MaskingTests(unittest.TestCase):
    def setUp(self):
        self.source = m.Capture.tree({"records": [
            {"path": "0", "role": "frame", "name": "Workspace", "objpath": "/window",
             "states": ["enabled"], "actions": []},
            {"path": "0.0", "role": "button", "name": "Open", "description": "Open",
             "actions": ["Press:Ctrl+P"], "states": [], "extents": [0, 0, 0, 0],
             "text": {"chars": 9, "snippet": "do-not-disclose"}},
        ]})
        self.root = self.source.refs["0"]
        self.child = self.source.refs["0.0"]

    def test_split_action_binding_and_keep_typed_empty_values(self):
        row = self.source.rows[self.child]
        self.assertEqual(row["action"], {"0": "Press"})
        self.assertEqual(row["shortcut"], {"0": "Ctrl+P"})
        self.assertEqual(row["geometry"], [0, 0, 0, 0])
        self.assertIs(m.fact(self.source.rows, self.child, "state.enabled"), False)
        self.assertEqual(self.source.rows[self.root]["action"], {})

    def test_random_masks_reproduce_and_shell_keeps_object_identity(self):
        for kind in ("random_nodes", "random_attributes", "semantic_shell"):
            self.assertEqual(m.mask_for(self.source, kind, seed=7, fraction=0.5),
                             m.mask_for(self.source, kind, seed=7, fraction=0.5))
        shell = m.mask_for(self.source, "semantic_shell", seed=7, fraction=1)
        payload = m.Session(self.source, deferred=shell).initial()
        self.assertEqual(m.accumulated([payload]), {self.child: {}, self.root: {}})

    def test_joint_mask_and_bounded_recovery(self):
        mask = m.mask_for(self.source, "attributes", fields=("name", "description"))
        session = m.Session(self.source, deferred=mask, explicit=True)
        initial = m.accumulated([session.initial()])
        self.assertNotIn("name", initial[self.child])
        self.assertNotIn("description", initial[self.child])
        delta = session.recover([self.child], ["name"])
        self.assertEqual(delta["nodes"][0]["fields"], {"name": "Open"})
        self.assertEqual(m.accumulated([session.fallback()]), self.source.rows)
        for refs, fields in ((["0.0"], ["name"]), ([self.child] * 49, ["name"]), ([self.child], ["raw"])):
            with self.assertRaises(ValueError):
                session.recover(refs, fields)

    def test_absent_deferred_and_denied_are_distinct(self):
        deferred = m.mask_for(self.source, "attributes", fields=("name", "text"))
        denied = m.mask_for(self.source, "attributes", fields=("text",))
        session = m.Session(self.source, deferred=deferred, denied=denied, explicit=True)
        row = next(r for r in session.initial()["nodes"] if r["ref"] == self.child)
        self.assertEqual(row["missing"]["accessible_id"], "unobservable")
        self.assertEqual(row["missing"]["name"], "not_loaded")
        self.assertEqual(row["missing"]["text"], "denied")
        reply = session.recover([self.child], ["accessible_id", "name", "text"])["nodes"][0]
        self.assertEqual(reply["fields"], {"name": "Open"})
        self.assertEqual(reply["missing"], {"accessible_id": "unobservable", "text": "denied"})

    def test_direct_expand_and_fallback_cannot_restore_denied_fields(self):
        denied = m.mask_for(self.source, "attributes", fields=("shortcut", "text"))
        for explicit in (False, True):
            session = m.Session(self.source, denied=denied, explicit=explicit)
            for payload in (session.initial(), session.recover([self.child], list(m.FIELDS)),
                            session.recover([self.root, self.child], ["action", "shortcut", "text"]),
                            session.fallback()):
                self.assertEqual(m.accumulated([payload])[self.child]["action"], {"0": "Press"})
                self.assertNotIn("Ctrl+P", m.encode(payload))
                self.assertNotIn("do-not-disclose", m.encode(payload))

    def test_hidden_parent_relation_does_not_leak_through_fallback(self):
        mask = m.Mask(nodes=frozenset({self.root}))
        for explicit in (False, True):
            session = m.Session(self.source, denied=mask, explicit=explicit)
            visible = m.accumulated([session.fallback()])
            self.assertNotIn(self.root, visible)
            self.assertNotIn("relations", visible[self.child])
            if not explicit:
                self.assertNotIn(self.root, m.encode(session.fallback()))
        deferred = m.Session(self.source, deferred=mask, explicit=True)
        self.assertEqual(deferred.initial()["missing_nodes"], {self.root: "not_loaded"})
        self.assertNotIn("relations", m.accumulated([deferred.initial()])[self.child])
        self.assertEqual(m.accumulated([deferred.fallback()])[self.child]["relations"], self.root)

    def test_projection_has_no_mutable_source_alias(self):
        session = m.Session(self.source)
        result = session.recover([self.child], ["action"])
        result["nodes"][0]["fields"]["action"]["0"] = "changed"
        self.assertEqual(self.source.rows[self.child]["action"]["0"], "Press")

    def test_marker_alone_cannot_supply_evidence(self):
        bundle = [[(self.child, "name", "Open")], [(self.child, "description", "Open")]]
        for field in ("name", "description"):
            part = m.mask_for(self.source, "attributes", fields=(field,))
            visible = m.accumulated([m.Session(self.source, deferred=part, explicit=True).initial()])
            self.assertEqual(run.grade(visible, bundle)["status"], "sufficient")
        joint = m.mask_for(self.source, "attributes", fields=("name", "description"))
        payload = m.Session(self.source, deferred=joint, explicit=True).initial()
        self.assertEqual(run.grade(m.accumulated([payload]), bundle)["status"], "missing")

    def test_cost_prefixes_charge_requests_responses_and_full_retransmission(self):
        question = {"query": "Open", "category": "操作发现"}
        rows = {row["strategy"]: row for row, _ in run.costs(question, m.Session(self.source))}
        self.assertEqual(rows["expanded"]["total_bytes"], rows["on_demand"]["total_bytes"])
        self.assertEqual(rows["fallback"]["total_bytes"],
                         rows["expanded"]["total_bytes"] + rows["full_once"]["total_bytes"])

    def test_text_adapter_uses_the_same_policy_and_has_no_reference_argument(self):
        denied = m.mask_for(self.source, "attributes", fields=("text",))
        session = m.Session(self.source, denied=denied, explicit=True)
        replies = iter([Reply(json.dumps({"op": "fallback"})), Reply(json.dumps({"op": "insufficient"}))])
        transcript = run_trial("Read the button text.", session, lambda _: next(replies))
        self.assertEqual(len(transcript["replies"]), 2)
        for _, message in transcript["messages"]:
            self.assertNotIn("do-not-disclose", message)

    def test_actual_sources_and_references_agree(self):
        captures, questions, expected, _ = run.inputs(ROOT.parent / "zp-exp-001" / "logs")
        self.assertEqual(sum(q["split"] == "heldout" for q in questions), 23)
        self.assertEqual(sum(value is None for value in expected.values()), 5)
        self.assertFalse(any("accessible_id" in row for row in captures["B"].rows.values()))
        self.assertTrue(all("accessible_id" in row for row in captures["E03"].rows.values()))
        self.assertFalse(any("relations" in row for row in captures["E07"].rows.values()))


if __name__ == "__main__":
    unittest.main()
