#!/usr/bin/env python3
"""Run EXP-002B locally. Neither the router nor the text-model bridge sees references."""

import argparse
import hashlib
import json
import platform
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from masking import (
    FIELDS, MISSING, Capture, Mask, Session, accumulated, byte_count, encode, fact, mask_for,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE_FILES = {"B": "B_kate_tree.json", "E03": "E_snap_03_typed.json", "E07": "E_snap_07_saved.json"}
SEEDS = (7, 19, 31, 43, 59, 71, 89, 101)
STYLES = ("silent", "explicit")
KINDS = ("not_loaded", "denied")
QUERY_FIELDS = {
    "文本读取": ("text", "description", "role", "name"),
    "操作发现": ("action", "description", "states", "name", "role"),
    "菜单导航": ("relations", "role", "name"),
    "快捷键识别": ("action", "shortcut", "relations", "name"),
    "控件定位": ("geometry", "role", "name", "states"),
    "启用状态判断": ("states", "action", "description", "name"),
    "隐藏操作发现": ("action", "shortcut", "states", "name"),
    "界面状态判断": ("states", "value", "name", "role"),
    "对象标识": ("accessible_id", "states", "text", "role", "name"),
}
JOINT = (
    ("name", "description"), ("name", "role"), ("action", "shortcut"),
    ("role", "relations"), ("geometry", "relations"), ("accessible_id", "text"),
)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def jsonl(path, rows):
    path.write_text("".join(encode(row) + "\n" for row in rows), encoding="utf-8")


def inputs(source):
    raw_docs = {label: load(source / filename) for label, filename in SOURCE_FILES.items()}
    captures = {"B": Capture.tree(raw_docs["B"])}
    for label in ("E03", "E07"):
        captures[label] = Capture.editor_summary(raw_docs[label])
    fingerprints = {
        SOURCE_FILES[label]: hashlib.sha256(encode(doc).encode("utf-8")).hexdigest()
        for label, doc in raw_docs.items()
    }
    legacy = ROOT.parent / "zp-exp-002" / "benchmarks"
    refs = load(legacy / "reference.json")
    questions = []
    for raw in load(legacy / "questions.json"):
        if raw["stratum"] != "atspi":
            continue
        q = {**raw, "capture": "B", "split": "legacy"}
        questions.append(q)
    held = load(ROOT / "benchmarks" / "reference.json")
    questions += [{**q, "split": "heldout"} for q in load(ROOT / "benchmarks" / "questions.json")]
    expected = {}
    for q in questions:
        ident = q["id"]
        capture = captures[q["capture"]]
        if q["split"] == "legacy":
            record = refs[ident]
            alternatives = [[(path, translate(key, value), value)
                             for _, path, key, value in record.get("evidence", [])]]
            missing = [item[1:] for item in record.get("unavailable", [])]
        else:
            alternatives = held[ident].get("alternatives", [])
            missing = held[ident].get("missing", [])
        if missing:
            for path, key in missing:
                if fact(capture.rows, capture.refs[path], key) is not MISSING:
                    raise ValueError(f"{ident}: expected an unobserved raw field")
            expected[ident] = None
            continue
        bundles = []
        for bundle in alternatives:
            atoms = []
            for path, key, value in bundle:
                if key == "relations" and value is not None:
                    value = capture.refs[value]
                ref = capture.refs[path]
                if not equal(fact(capture.rows, ref, key), value):
                    raise ValueError(f"{ident}: raw evidence disagreement at {path}/{key}")
                atoms.append((ref, key, value))
            if not atoms:
                raise ValueError(f"{ident}: empty evidence bundle")
            bundles.append(atoms)
        if not bundles:
            raise ValueError(f"{ident}: missing reference")
        expected[ident] = bundles
    return captures, questions, expected, fingerprints


def translate(key, value):
    if key == "extents":
        return "geometry"
    if key == "parent":
        return "relations"
    if key.startswith("action.") and ":" in value:
        return key.replace("action.", "legacy_action.", 1)
    return key


def equal(actual, expected):
    return type(actual) is type(expected) and actual == expected


def grade(observed, bundles):
    if bundles is None:
        return {"status": "raw_insufficient", "evidence": None, "missing_fields": []}
    best = None
    for bundle in bundles:
        missing = [key for ref, key, value in bundle if not equal(fact(observed, ref, key), value)]
        score = 1 - len(missing) / len(bundle)
        if best is None or score > best["evidence"]:
            best = {"status": "sufficient" if not missing else "partial" if score else "missing",
                    "evidence": score, "missing_fields": missing}
    return best


def stats(grades):
    counts = Counter(row["status"] for row in grades)
    answerable = [row["evidence"] for row in grades if row["evidence"] is not None]
    return {
        **{key: counts[key] for key in ("sufficient", "partial", "missing", "raw_insufficient")},
        "mean_evidence": statistics.mean(answerable) if answerable else None,
    }


def campaigns():
    yield "none", None, {"kind": "attributes"}
    for field in FIELDS:
        yield field, None, {"kind": "attributes", "fields": (field,)}
    for fields in JOINT:
        yield "+".join(fields), None, {"kind": "attributes", "fields": fields}
    for kind in ("random_nodes", "random_attributes", "semantic_shell"):
        for fraction in (0.25, 0.50):
            for seed in SEEDS:
                yield f"{kind}/{fraction:.2f}", seed, {"kind": kind, "fraction": fraction, "seed": seed}


def run_ablations(captures, questions, expected):
    for label, capture in captures.items():
        splits = defaultdict(list)
        for question in questions:
            if question["capture"] == label:
                splits[question["split"]].append(question["id"])
        for campaign, seed, parameters in campaigns():
            mask = mask_for(capture, **parameters)
            masked_cells = len(mask.cells) + sum(len(capture.rows[ref]) for ref in mask.nodes)
            for cause in KINDS:
                for style in STYLES:
                    session = Session(capture, explicit=style == "explicit",
                                      **{"deferred" if cause == "not_loaded" else "denied": mask})
                    initial, fallback = session.initial(), session.fallback()
                    views = [accumulated([payload]) for payload in (initial, fallback)]
                    if cause == "not_loaded" and views[1] != capture.rows:
                        raise AssertionError("Deferred full recovery differs from source")
                    if cause == "denied" and views[0] != views[1]:
                        raise AssertionError("Fallback changed a denied view")
                    for split, ids in splits.items():
                        pre, post = [[grade(view, expected[ident]) for ident in ids] for view in views]
                        yield {
                            "capture": label, "split": split, "mask": campaign, "seed": seed,
                            "cause": cause, "style": style, "masked_cells": masked_cells,
                            "addressable_hidden_nodes": len(initial.get("missing_nodes", {})),
                            "initial_bytes": byte_count(initial), "fallback_bytes": byte_count(fallback),
                            "initial": stats(pre), "fallback": stats(post),
                            "case_outcomes": dict(zip(ids, (row["status"] for row in pre))),
                        }


def rank(query, observation):
    terms = set(query.casefold().split())
    scored = []
    for ref, fields in observation.items():
        label = " ".join(fields.get(key, "") for key in ("name", "description")).casefold()
        role = fields.get("role", "").casefold()
        score = sum(3 if term in label else 1 if term in role else 0 for term in terms)
        scored.append((-score, ref))
    return [ref for _, ref in sorted(scored)]


def costs(question, session):
    # Plan the same prefixes for both reporting styles, without consulting grades.
    answers = []
    requests = []
    payloads = []

    def add(stage, request, reply):
        requests.append(byte_count(request))
        payloads.append(byte_count(reply))
        answers.append(reply)
        return {"strategy": stage, "request_bytes": sum(requests), "response_bytes": sum(payloads),
                "total_bytes": sum(requests) + sum(payloads), "requests": len(answers)}, accumulated(answers)

    initial = session.initial()
    yield add("fixed", {"op": "initial"}, initial)
    initial_order = rank(question["query"], accumulated([initial]))
    fields = list(dict.fromkeys((*QUERY_FIELDS[question["category"]], "relations")))
    first = initial_order[:12]
    reply = session.recover(first, fields)
    demand = add("on_demand", {"op": "recover", "refs": first, "fields": fields}, reply)
    yield demand
    parents = [row["fields"]["relations"] for row in reply["nodes"]
               if row["fields"].get("relations") in initial_order]
    extra = [ref for ref in dict.fromkeys(parents + initial_order) if ref not in first][:36]
    if extra:
        yield add("expanded", {"op": "recover", "refs": extra, "fields": fields}, session.recover(extra, fields))
    else:
        row, view = demand
        yield {**row, "strategy": "expanded"}, view
    full = session.fallback()
    yield add("fallback", {"op": "fallback"}, full)
    request, response = byte_count({"op": "fallback"}), byte_count(full)
    yield {"strategy": "full_once", "request_bytes": request, "response_bytes": response,
           "total_bytes": request + response, "requests": 1}, accumulated([full])


def run_costs(captures, questions, expected):
    for label, capture in captures.items():
        deferred = mask_for(capture, "attributes", fields=tuple(field for field in FIELDS if field not in ("name", "role")))
        for profile, deny in (("permitted", Mask()),
                              ("restricted", mask_for(capture, "attributes", fields=("text", "shortcut")))):
            for style in STYLES:
                session = Session(capture, deferred=deferred, denied=deny, explicit=style == "explicit")
                for q in questions:
                    if q["capture"] != label:
                        continue
                    for record, view in costs(q, session):
                        if any(key in view.get(ref, {}) for ref, key in deny.cells):
                            raise AssertionError("Restricted attribute escaped policy")
                        yield {"id": q["id"], "capture": label, "split": q["split"],
                               "style": style, "profile": profile, **record, **grade(view, expected[q["id"]])}


def distribution(xs):
    return {"min": min(xs), "median": statistics.median(xs), "max": max(xs)}


def summarize(ablations, cost_rows, captures, fingerprints):
    groups = defaultdict(list)
    for row in ablations:
        key = "/".join(row[name] for name in ("capture", "split", "cause", "style", "mask"))
        groups[key].append(row)
    ablation_summary = {
        key: {"runs": len(rows), "initial_bytes": distribution([r["initial_bytes"] for r in rows]),
              "masked_cells": distribution([r["masked_cells"] for r in rows]),
              "addressable_hidden_nodes": distribution([r["addressable_hidden_nodes"] for r in rows]),
              "initial_sufficient": distribution([r["initial"]["sufficient"] for r in rows]),
              "mean_evidence": distribution([r["initial"]["mean_evidence"] for r in rows]),
              "fallback_sufficient": distribution([r["fallback"]["sufficient"] for r in rows])}
        for key, rows in groups.items()
    }
    groups.clear()
    for row in cost_rows:
        key = "/".join(row[name] for name in ("capture", "split", "profile", "style", "strategy"))
        groups[key].append(row)
    cost_summary = {
        key: {**stats(rows), "total_bytes": distribution([r["total_bytes"] for r in rows])}
        for key, rows in groups.items()
    }
    return {
        "python": platform.python_version(), "system": platform.system(), "seeds": SEEDS,
        "source_sha256_compact": fingerprints,
        "source_availability": {label: {"objects": len(capture.rows), "observed_fields": {
            key: sum(key in row for row in capture.rows.values()) for key in FIELDS}}
            for label, capture in captures.items()},
        "ablation": ablation_summary, "cost": cost_summary,
        "model": {"status": "not_run", "measurements": None},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT.parent / "zp-exp-001" / "logs")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    if any(args.output.resolve().is_relative_to(path.resolve())
           for path in (args.source, ROOT.parent / "zp-exp-001", ROOT.parent / "zp-exp-002")):
        parser.error("Output must be outside the inherited experiment directories")
    captures, questions, expected, fingerprints = inputs(args.source)
    ablations = list(run_ablations(captures, questions, expected))
    cost_rows = list(run_costs(captures, questions, expected))
    args.output.mkdir(parents=True, exist_ok=True)
    jsonl(args.output / "ablation.jsonl", ablations)
    jsonl(args.output / "costs.jsonl", cost_rows)
    # Record missing field categories only, never source text or reference values.
    failures = [row for row in cost_rows if row["split"] == "heldout" and row["style"] == "silent"
                and row["strategy"] in ("expanded", "fallback") and row["status"] != "sufficient"]
    jsonl(args.output / "failures.jsonl", failures)
    dump(args.output / "summary.json", summarize(ablations, cost_rows, captures, fingerprints))
    print(f"{len(questions)} questions, {len(ablations)} ablation rows, {len(cost_rows)} cost rows")


if __name__ == "__main__":
    main()
