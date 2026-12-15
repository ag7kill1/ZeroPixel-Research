"""Content-addressed plan. The evaluator key is never part of a public task."""
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from llm_experiment.adapter import Options, endpoint_for
from llm_experiment.budget import Limits, Pricing
from .common import canonical, digest, read, save
from .retrieval import RetrievalConfig


def revision():
    return None


def source_id():
    root = Path(__file__).resolve().parents[1]
    return digest({p.relative_to(root).as_posix(): p.read_text(encoding="utf8")
                   for folder in ("uef", "llm_experiment")
                   for p in sorted((root / folder).glob("*.py"))})


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise ValueError("expected an opaque identifier")
    return value


@dataclass(frozen=True)
class ExperimentManifest:
    raw: bytes

    @classmethod
    def freeze(cls, spec, truth, responses=None):
        for u in spec["units"]:
            paths = truth[u["task"]]["acceptable"]
            if not isinstance(paths, list) or not all(identifier(p) for p in paths):
                raise ValueError("invalid evaluator key")
        return cls.build(spec, digest(truth), digest(responses) if responses is not None else None)

    @classmethod
    def build(cls, spec, truth_hash, fixture_hash):
        allowed = {"base_url", "options", "limits", "pricing", "price_source", "timeout_seconds",
                   "seed", "split", "retrieval", "nodes", "units"}
        if set(spec) != allowed:
            raise ValueError("unexpected or missing specification fields")
        options = Options(**spec["options"])
        limits = Limits(**spec["limits"])
        Pricing(**spec["pricing"])
        RetrievalConfig(**spec["retrieval"])
        endpoint_for(spec["base_url"])
        timeout = spec["timeout_seconds"]
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("invalid timeout")
        permitted = set()
        ids = set()
        for node in spec["nodes"]:
            key = identifier(node["id"])
            if key in ids:
                raise ValueError("duplicate snapshot identifier")
            ids.add(key)
            if node.get("access", "available") == "available":
                permitted.add(key)
                for field in ("name", "role", "description", "module"):
                    if node.get(field) is not None and not isinstance(node[field], str):
                        raise ValueError("expected text field")
                actions = node.get("actions")
                if node.get("enabled") is not None and type(node["enabled"]) is not bool:
                    raise ValueError("invalid enabled state")
                if actions is not None and (not isinstance(actions, list)
                                             or not all(isinstance(a, str) for a in actions)):
                    raise ValueError("invalid actions")
        if limits.max_retries or options.max_tokens > limits.max_output_per_call:
            raise ValueError("v0.1 requires zero retries and a bounded response")
        if type(spec["seed"]) is not int or not spec["price_source"] or not spec["split"]:
            raise ValueError("missing provenance")
        seen = set()
        cells = set()
        requests = {}
        for unit in spec["units"]:
            for k in ("id", "task", "group", "env"):
                identifier(unit[k])
            cell = (unit["task"], unit["group"], unit["env"], unit["repeat"])
            if unit["id"] in seen or cell in cells or not isinstance(unit["intent"], str):
                raise ValueError("duplicate unit or invalid intent")
            seen.add(unit["id"])
            cells.add(cell)
            initial = unit.get("initial", [])
            if (not isinstance(initial, list) or not set(initial) <= permitted
                    or len(set(initial)) != len(initial)):
                raise ValueError("invalid or unauthorized initial observation")
            for key in ("steps", "k", "repeat"):
                if type(unit[key]) is not int or unit[key] < 1:
                    raise ValueError(key)
            if type(unit["extra"]) is not int or not 0 <= unit["extra"] < unit["steps"]:
                raise ValueError("acquisition requires a subsequent decision")
            if "rewrite" in unit:
                ref = identifier(unit["rewrite"])
                binding = (unit["task"], unit["intent"], unit["repeat"])
                if requests.setdefault(ref, binding) != binding or "initial" in unit:
                    raise ValueError("ambiguous shared rewrite")
        if not seen:
            raise ValueError("empty plan")
        return cls(canonical(dict(protocol="uef-0.1", code=source_id(), inputs=digest(spec),
                                  snapshot=digest(spec["nodes"]), truth=truth_hash,
                                  fixture=fixture_hash, spec=spec)))

    @property
    def data(self):
        return json.loads(self.raw)

    @property
    def sha(self):
        return digest(self.data)

    def write(self, path):
        save(path, {"sha256": self.sha, "manifest": self.data})

    @classmethod
    def load(cls, path):
        item = read(path)
        m = cls(canonical(item["manifest"]))
        if m.sha != item["sha256"]:
            raise ValueError("manifest hash mismatch")
        return m

    def verify(self):
        d = self.data
        if self != self.build(d["spec"], d["truth"], d["fixture"]):
            raise ValueError("code or inputs changed")
        return d["spec"]
