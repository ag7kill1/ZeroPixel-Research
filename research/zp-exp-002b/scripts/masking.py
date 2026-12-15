"""Snapshot-only semantic masking and a bounded, policy-checked read interface."""

import hashlib
import random
import sys
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

EXP002 = Path(__file__).resolve().parents[2] / "zp-exp-002"
sys.path.insert(0, str(EXP002))
from representations.views import MISSING, encode, flag_list, is_error, nodes_of, parent_of, rectangle, slots

FIELDS = (
    "name", "description", "role", "action", "shortcut", "accessible_id",
    "geometry", "states", "text", "relations", "value", "object_path",
)
MAX_REFS = 48


class Capture:
    def __init__(self, label, by_path):
        self.refs = {
            path: hashlib.blake2s(f"{label}/{path}".encode(), digest_size=8).hexdigest()
            for path in by_path
        }
        if len(set(self.refs.values())) != len(by_path):
            raise ValueError("Snapshot reference collision")
        self.rows = {}
        for path, fields in by_path.items():
            row = fields.copy()
            if "relations" in row and row["relations"] is not None:
                row["relations"] = self.refs[row["relations"]]
            self.rows[self.refs[path]] = row
        self.rows = dict(sorted(self.rows.items()))

    @classmethod
    def tree(cls, doc):
        records = nodes_of(doc)
        by_path = {}
        for path, node in records.items():
            fields = node_fields(node)
            parent = parent_of(path)
            if parent is None or parent in records:
                fields["relations"] = parent
            by_path[path] = fields
        return cls("B", by_path)

    @classmethod
    def editor_summary(cls, doc):
        kate = doc["atspi"]["kate"]
        # Join only explicitly captured records from this timestamp. Path prefixes are
        # not used to invent missing parents or children in a partial capture.
        by_path = {}
        for node in kate["editor_like"]:
            by_path[node["path"]] = node_fields(node)
            if isinstance(node.get("id"), str) and node["id"]:
                by_path[node["path"]]["accessible_id"] = node["id"]
        for node in kate["focus_nodes"]:
            if node["path"] in by_path and isinstance(node.get("name"), str):
                by_path[node["path"]]["name"] = node["name"]
        for node in kate["text_nodes"]:
            if node["path"] in by_path:
                by_path[node["path"]]["text"] = {"chars": node["chars"], "snippet": node["snippet"]}
        return cls(doc["label"], by_path)


def node_fields(node):
    fields = {}
    for source, target in (("name", "name"), ("role", "role"), ("description", "description"), ("objpath", "object_path")):
        value = node.get(source)
        if isinstance(value, str) and not is_error(value):
            fields[target] = value
    if rectangle(node.get("extents")):
        fields["geometry"] = node["extents"]
    if flag_list(node.get("states")):
        fields["states"] = node["states"]
    if isinstance(node.get("text"), dict):
        fields["text"] = {key: value for key, value in node["text"].items() if value is not None and not is_error(value)}
    if isinstance(node.get("value"), dict):
        fields["value"] = node["value"]
    if isinstance(node.get("actions"), list):
        actions, bindings = {}, {}
        for index, slot in slots(node).items():
            action, _, binding = slot.partition(":")
            if action and not is_error(action):
                actions[index] = action
                if binding:
                    bindings[index] = binding
        # An empty action list was observed. A binding is present only when recorded.
        if actions or not node["actions"]:
            fields["action"] = actions
        if bindings:
            fields["shortcut"] = bindings
    return fields


@dataclass(frozen=True)
class Mask:
    nodes: frozenset = frozenset()
    cells: frozenset = frozenset()


def mask_for(capture, kind, *, seed=0, fraction=0.3, fields=()):
    if not 0 <= fraction <= 1 or any(field not in FIELDS for field in fields):
        raise ValueError("Invalid mask fraction or attribute")
    rng = random.Random(seed)
    records = capture.rows
    if kind in ("random_nodes", "semantic_shell"):
        picked = frozenset(rng.sample(list(records), round(fraction * len(records))))
        if kind == "random_nodes":
            return Mask(nodes=picked)
        return Mask(cells=frozenset((ref, key) for ref in picked for key in records[ref]))
    cells = [(ref, field) for ref, row in records.items() for field in FIELDS if field in row]
    if kind == "random_attributes":
        return Mask(cells=frozenset(rng.sample(cells, round(fraction * len(cells)))))
    if kind == "attributes":
        return Mask(cells=frozenset((ref, field) for ref, field in cells if field in fields))
    raise ValueError(f"Unknown mask kind: {kind}")


class Session:
    def __init__(self, capture, *, deferred=Mask(), denied=Mask(), explicit=False):
        self._capture = capture
        self._deferred = deferred
        self._denied = denied
        self._explicit = explicit

    def initial(self):
        return self._read(self._capture.rows, FIELDS, load=False)

    def recover(self, refs, fields):
        if (not isinstance(refs, list) or not refs or len(refs) > MAX_REFS
                or not all(isinstance(ref, str) and ref in self._capture.rows for ref in refs)):
            raise ValueError(f"Recovery requires 1 to {MAX_REFS} valid snapshot refs")
        if (not isinstance(fields, list) or not fields or len(fields) > len(FIELDS)
                or not all(isinstance(field, str) and field in FIELDS for field in fields)):
            raise ValueError("Recovery requires a nonempty attribute list")
        return self._read(dict.fromkeys(refs), dict.fromkeys(fields), load=True)

    def fallback(self):
        return self._read(self._capture.rows, FIELDS, load=True)

    def _read(self, refs, fields, *, load):
        result = {"nodes": []}
        missing_nodes = {}
        for ref in refs:
            if reason := self._node_status(ref, load):
                missing_nodes[ref] = reason
                continue
            row = self._capture.rows[ref]
            out = {"ref": ref, "fields": {}}
            missing = {}
            for field in fields:
                reason = self._field_status(ref, field, row, load)
                if reason:
                    missing[field] = reason
                else:
                    out["fields"][field] = deepcopy(row[field])
            if self._explicit and missing:
                out["missing"] = missing
            result["nodes"].append(out)
        if self._explicit and missing_nodes:
            result["missing_nodes"] = missing_nodes
        return result

    def _node_status(self, ref, load):
        if ref in self._denied.nodes:
            return "denied"
        if not load and ref in self._deferred.nodes:
            return "not_loaded"
        return None

    def _field_status(self, ref, field, row, load):
        if (ref, field) in self._denied.cells:
            return "denied"
        if field not in row:
            return "unobservable"
        # The only projected cross-record value is a parent ref. Do not publish
        # a pointer to a policy-hidden object via its permitted children.
        if field == "relations" and row[field] is not None:
            reason = self._node_status(row[field], load)
            if reason:
                return reason
        if not load and (ref, field) in self._deferred.cells:
            return "not_loaded"
        return None


def accumulated(payloads):
    observed = {}
    for payload in payloads:
        for row in payload["nodes"]:
            observed.setdefault(row["ref"], {}).update(row["fields"])
    return observed


def fact(observed, ref, key):
    row = observed.get(ref, {})
    head, _, part = key.partition(".")
    if head == "state":
        return part in row["states"] if "states" in row else MISSING
    if head == "legacy_action":
        verb = row.get("action", {}).get(part, MISSING)
        binding = row.get("shortcut", {}).get(part)
        return verb + ":" + binding if verb is not MISSING and binding else MISSING
    if part:
        return row.get(head, {}).get(part, MISSING)
    return row.get(head, MISSING)


def byte_count(payload):
    return len(encode(payload).encode("utf-8"))
