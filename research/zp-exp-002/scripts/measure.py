#!/usr/bin/env python3
"""Reproduce EXP-002 from local EXP-001 JSON without contacting a desktop or network."""

import argparse
import hashlib
import json
import platform
import re
import statistics
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from representations import views as v

MISSING = v.MISSING
STATIC_VIEWS = ("B0", "B1", "B2", "B3", "B4")
QUERY_VIEWS = {"B5": 12, "B5-wide": 48}
OUTCOMES = ("sufficient", "partial", "missing", "raw_insufficient")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def size(value):
    return len(value.encode("utf-8"))


def field_status(value):
    if value is MISSING:
        return "missing"
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if v.is_error(value) or isinstance(value, (list, dict)) and any(
        field_status(item) == "error" for item in (value.values() if isinstance(value, dict) else value)
    ):
        return "error"
    if isinstance(value, (list, dict, str)) and not value:
        return "empty"
    return "present"


def repeated(values):
    counts = Counter(values)
    return {
        "entries": counts.total(),
        "unique": len(counts),
        "repeated_groups": sum(n > 1 for n in counts.values()),
        "excess_entries": sum(n - 1 for n in counts.values()),
    }


def describe_tree(tree, text_log):
    nodes = v.nodes_of(tree)
    parents = Counter(v.parent_of(path) for path in nodes)
    fields = sorted(set().union(*(node.keys() for node in nodes.values())))
    attributes = {}
    for key in fields:
        values = [node.get(key, MISSING) for node in nodes.values()]
        attributes[key] = {
            "quality": Counter(map(field_status, values)),
            "bytes": sum(size(v.encode({key: val})) - 2 for val in values if val is not MISSING),
        }
    states = {}
    for name in ("enabled", "sensitive", "visible", "showing", "focused", "active"):
        states[name] = Counter(field_status(v.flag(node, name)).replace("missing", "unknown")
                               for node in nodes.values())
    actions = [v.slots(node) for node in nodes.values()]
    geometries = [node.get("extents") for node in nodes.values()]
    texts = [node["text"] for node in nodes.values() if isinstance(node.get("text"), dict)]
    interfaces = Counter(iface for node in nodes.values()
                         if v.flag_list(node.get("interfaces")) for iface in node["interfaces"])
    raw_bytes = size(v.encode(tree))
    duplicates = {}
    for key in ("name", "description", "snippet"):
        values = [item[key] for item in (texts if key == "snippet" else nodes.values())
                  if v.usable_text(item.get(key))]
        duplicates[key] = repeated(values)
    duplicates["action_slots"] = repeated(slot for action in actions for slot in action.values())
    return {
        "nodes": len(nodes), "roles": Counter(node["role"] for node in nodes.values()),
        "containers_observed": sum(path in parents for path in nodes),
        "leaves_observed": sum(path not in parents for path in nodes),
        "orphan_paths": sum(parent is not None and parent not in nodes for parent in parents),
        "depth": Counter(node["depth"] for node in nodes.values() if type(node.get("depth")) is int),
        "collection_markers": Counter(record.get("note", "other") for record in tree["records"] if "role" not in record),
        "child_error_lines": len(re.findall(r"<child-error:[^>]+>", text_log)),
        "names_nonempty": sum(v.usable_text(node.get("name")) for node in nodes.values()),
        "descriptions_nonempty": sum(v.usable_text(node.get("description")) for node in nodes.values()),
        "interfaces": interfaces,
        "text_records": len(texts),
        "text_chars_positive": sum(type(item.get("chars")) is int and item["chars"] > 0 for item in texts),
        "text_snippets_nonempty": sum(v.usable_text(item.get("snippet")) for item in texts),
        "text_snippets_shorter_than_chars": sum(
            v.usable_text(item.get("snippet")) and type(item.get("chars")) is int
            and len(item["snippet"]) < item["chars"] for item in texts
        ),
        "text_count_quality": Counter(field_status(item.get("chars", MISSING)) for item in texts),
        "text_snippet_quality": Counter(field_status(item.get("snippet", MISSING)) for item in texts),
        "nodes_with_action_slots": sum(bool(action) for action in actions),
        "action_slots": sum(map(len, actions)),
        "action_interface_empty_list": sum(
            "Action" in (node.get("interfaces") or []) and node.get("actions") == []
            for node in nodes.values()
        ),
        "enabled_action_slots": sum(len(v.slots(node)) for node in nodes.values() if v.flag(node, "enabled") is True),
        "hidden_action_slots": sum(len(v.slots(node)) for node in nodes.values() if v.flag(node, "visible") is False),
        "states": states,
        "visible_showing": Counter(
            "/".join(field_status(v.flag(node, name)) for name in ("visible", "showing"))
            .replace("missing", "unknown") for node in nodes.values()
        ),
        "geometry": {
            "valid_rectangles": sum(v.rectangle(rect) for rect in geometries),
            "zero_both_dimensions": sum(v.rectangle(rect) and rect[2:] == [0, 0] for rect in geometries),
            "zero_either_dimension": sum(v.rectangle(rect) and 0 in rect[2:] for rect in geometries),
            "positive_dimensions_valid_origin": sum(v.positive_geometry(rect) for rect in geometries),
            "explicit_no_component": sum(node.get("extents_error") == "no-Component-interface" for node in nodes.values()),
            "other_extent_errors": sum(
                bool(node.get("extents_error")) and node["extents_error"] != "no-Component-interface"
                for node in nodes.values()
            ),
        },
        "duplicates": duplicates,
        "fields": attributes,
        "raw_compact_bytes": raw_bytes,
        "raw_structural_and_header_bytes": raw_bytes - sum(field["bytes"] for field in attributes.values()),
    }


def match(actual, expected):
    return type(actual) is type(expected) and actual == expected


def lookup(doc, path):
    for part in path:
        if isinstance(part, dict) and isinstance(doc, list):
            matches = [entry for entry in doc if isinstance(entry, dict)
                       and all(match(entry.get(k, MISSING), val) for k, val in part.items())]
            doc = matches[0] if len(matches) == 1 else MISSING
        elif isinstance(doc, dict) and isinstance(part, str):
            doc = doc.get(part, MISSING)
        else:
            return MISSING
    return doc


def outcome(hits, total):
    return "sufficient" if hits == total else "partial" if hits else "missing"


def benchmark(questions, refs, source, snapshots, views, query_views):
    if len({q["id"] for q in questions}) != len(questions) or {q["id"] for q in questions} != set(refs):
        raise ValueError("Question and reference IDs must match without duplicates")
    results = []
    for question in questions:
        ident = question["id"]
        ref = refs[ident]
        dynamic = question.get("stratum") == "dynamic"
        if dynamic:
            def read(origin, path):
                return lookup(snapshots[origin], path)
        else:
            read = source.fact
        evidence = ref.get("evidence", [])
        for *address, expected in evidence:
            if not match(read(*address), expected):
                raise ValueError(f"{ident} disagrees with its raw reference at {address}")
        row = {"id": ident, "category": question["category"], "stratum": question["stratum"],
               "reference_atoms": len(evidence)}
        if "unavailable" in ref:
            for address in ref["unavailable"]:
                if read(*address) is not MISSING:
                    raise ValueError(f"{ident}: expected an uncaptured raw field at {address}")
            if not ref["unavailable"]:
                raise ValueError(f"{ident}: raw absence requires evidence")
            row["raw"] = "raw_insufficient"
        elif evidence:
            row["raw"] = "sufficient"
        else:
            raise ValueError(f"{ident}: no reference evidence")
        if not dynamic:
            modes = {**views, **query_views[ident]}
            row["views"] = {}
            for mode, view in modes.items():
                absent = [index for index, (*address, expected) in enumerate(evidence, start=1)
                          if not match(view.fact(*address), expected)]
                status = row["raw"] if row["raw"] == "raw_insufficient" else outcome(len(evidence) - len(absent), len(evidence))
                row["views"][mode] = {"status": status, "missing_atoms": absent}
        results.append(row)
    return results


def info_atoms(source, system, fields):
    items = source.nodes if system == "atspi" else source.dbus
    for ident in items:
        for field in fields:
            value = source.fact(system, ident, field)
            if field_status(value) in {"present", "true", "false"} or field == "text.chars" and value == 0:
                yield system, ident, field, value


def measure(build, repeats):
    data = build()
    payload = v.encode(data)
    times = []
    for _ in range(repeats):
        start = perf_counter_ns()
        v.encode(build())
        times.append(perf_counter_ns() - start)
    return data, {
        "nodes": len(v.nodes_of(data)), "bytes": size(payload), "characters": len(payload),
        "milliseconds": [round(value / 1e6, 3) for value in sorted(times)],
        "median_ms": round(statistics.median(times) / 1e6, 3),
    }


def retention(view, info, ops, dbus_info, dbus_objects):
    return {
        "info_retained": sum(match(view.fact(*address), val) for *address, val in info),
        "info_total": len(info),
        "loss_by_field": Counter(address[-1] for *address, val in info
                                 if not match(view.fact(*address), val)),
        "operations_retained": sum(match(view.fact(*address), val) for *address, val in ops),
        "operations_total": len(ops),
        "dbus_properties_retained": sum(match(view.fact(*address), val) for *address, val in dbus_info),
        "dbus_properties_total": len(dbus_info),
        "dbus_loss_by_field": Counter(address[-1] for *address, val in dbus_info
                                      if not match(view.fact(*address), val)),
        "dbus_objects_retained": len(view.dbus.keys() & dbus_objects),
        "dbus_objects_total": len(dbus_objects),
    }


def benchmark_rates(rows, mode, stratum):
    relevant = [row for row in rows if row["stratum"] == stratum]
    counts = Counter(row["views"][mode]["status"] for row in relevant)
    answerable = [row for row in relevant if row["raw"] == "sufficient"]
    atoms = sum(row["reference_atoms"] for row in answerable)
    return {
        "outcomes": {status: counts[status] for status in OUTCOMES},
        "answerable": len(answerable), "atoms": atoms,
        "retained_atoms": atoms - sum(len(row["views"][mode]["missing_atoms"]) for row in answerable),
    }


def summarize_dynamic(snapshots):
    rows = []
    previous = None
    for label, snap in snapshots.items():
        atspi, dbus = snap["atspi"], snap["dbus"]
        kate = atspi["kate"]
        enables = {item["action"]: item.get("enabled") for item in dbus.get("actions", [])}
        rows.append({
            "snapshot": label, "capture": "summary_only", "tree_records_captured": "records" in kate,
            "reported_nodes": kate["nodes"], "dialog_role_count": kate["roles"].get("dialog", 0),
            "window_records": len(kate["windows"]), "focus_records": len(kate["focus_nodes"]),
            "nonempty_text_records": len(kate["text_nodes"]), "editor_like_records": len(kate["editor_like"]),
            "reports_active_frame": atspi["active_frame"] is not None,
            "dbus_actions": len(enables), "dbus_enabled": sum(val is True for val in enables.values()),
            "dbus_disabled": sum(val is False for val in enables.values()),
            "dbus_unknown_enabled": sum(val is None for val in enables.values()),
            "newly_enabled": [] if previous is None else sorted(
                key for key, val in enables.items() if val is True and previous.get(key) is False
            ),
        })
        previous = enables
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT.parent / "zp-exp-001" / "logs")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--emit-views", type=Path, help="Optional local-only directory for full observation payloads")
    parser.add_argument("--repeats", type=int, default=7, help="CPU timing repeats after one warm-up")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least one")
    protected = (args.source.resolve(), (ROOT.parent / "zp-exp-001").resolve())
    if any(path and path.resolve().is_relative_to(directory)
           for path in (args.output, args.emit_views) for directory in protected):
        parser.error("Output must be outside the EXP-001 source directory")
    tree = load(args.source / "B_kate_tree.json")
    dbus = load(args.source / "C_actions.json")
    snapshots = {file.stem.removeprefix("E_snap_"): load(file)
                 for file in sorted(args.source.glob("E_snap_*.json"))}
    questions = load(ROOT / "benchmarks" / "questions.json")
    refs = load(ROOT / "benchmarks" / "reference.json")
    source = v.Evidence(tree, dbus)
    metrics = {"environment": {"python": platform.python_version(), "system": platform.system(),
                               "release": platform.release(), "machine": platform.machine(),
                               "timing_repeats": args.repeats, "tokens": None}, "views": {}}
    fixed = {}
    queried = {}
    info = list(info_atoms(source, "atspi", v.FIELDS))
    ops = [("atspi", path, f"action.{slot}", value) for path, actions in source.operations.items()
           for slot, value in actions.items()]
    dbus_fields = sorted(set().union(*(record.keys() for record in dbus)) - {"action"})
    dbus_info = list(info_atoms(source, "dbus", dbus_fields))
    dbus_objects = set(source.dbus)
    if args.emit_views:
        args.emit_views.mkdir(parents=True, exist_ok=True)

    def run(name, build):
        data, record = measure(build, args.repeats)
        if args.emit_views:
            (args.emit_views / f"{name}.json").write_text(v.encode(data), encoding="utf-8")
        view = v.Evidence(data)
        return data, view, {**record, **retention(view, info, ops, dbus_info, dbus_objects)}

    builders = (
        lambda: tree, lambda: v.visible(tree), lambda: v.semantic(tree),
        lambda: v.action_oriented(tree), lambda: v.fused(tree, dbus),
    )
    for mode, build in zip(STATIC_VIEWS, builders):
        data, fixed[mode], metrics["views"][mode] = run(mode, build)
        if mode == "B4":
            links = data["candidates"]
            by_object = Counter(link["dbus"] for link in links)
            metrics["fusion"] = {
                "raw_union_bytes": size(v.encode({"atspi": tree, "dbus": dbus})),
                "semantic_plus_full_catalog_bytes": size(v.encode({"atspi": v.semantic(tree), "dbus": dbus})),
                "projected_catalog_bytes": size(v.encode(data["dbus"])),
                "candidate_link_bytes": size(v.encode(links)), "candidate_links": len(links),
                "name_and_binding_links": sum("binding" in link["basis"] for link in links),
                "dbus_objects_with_candidates": len(by_object),
                "dbus_objects_with_multiple_candidates": sum(count > 1 for count in by_object.values()),
                "dbus_objects_without_candidates": len(dbus) - len(by_object),
                "confirmed_links": 0,
                "links": links,
            }
    metrics["queries"] = {mode: {} for mode in QUERY_VIEWS}
    for question in questions:
        if question["stratum"] == "dynamic":
            continue
        ident, query = question["id"], question["query"]
        queried[ident] = {}
        for mode, limit in QUERY_VIEWS.items():
            _, queried[ident][mode], record = run(f"{mode}-{ident}", lambda: v.task_aware(tree, query, limit))
            metrics["queries"][mode][ident] = record
    rows = benchmark(questions, refs, source, snapshots, fixed, queried)
    metrics["benchmark"] = {
        mode: {group: benchmark_rates(rows, mode, group) for group in ("atspi", "mixed")}
        for mode in (*STATIC_VIEWS, *QUERY_VIEWS)
    }
    answerable = [row["id"] for row in rows if row["stratum"] == "atspi" and row["raw"] == "sufficient"]
    metrics["query_summary"] = {}
    for mode, records in metrics["queries"].items():
        fields = ("nodes", "bytes", "characters", "info_retained", "operations_retained", "median_ms")
        metrics["query_summary"][mode] = summary = {"queries": len(answerable)}
        for field in fields:
            values = [records[ident][field] for ident in answerable]
            summary[field] = {"min": min(values), "median": statistics.median(values), "max": max(values)}
    metrics["source_sha256_compact"] = {
        name: hashlib.sha256(v.encode(data).encode("utf-8")).hexdigest()
        for name, data in {
            "B_kate_tree.json": tree, "C_actions.json": dbus,
            **{f"E_snap_{name}.json": data for name, data in snapshots.items()},
        }.items()
    }
    args.output.mkdir(parents=True, exist_ok=True)
    dump(args.output / "source_stats.json", describe_tree(
        tree, (args.source / "B_kate_tree.log").read_text(encoding="utf-8")
    ))
    dump(args.output / "comparison.json", metrics)
    dump(args.output / "dynamic.json", summarize_dynamic(snapshots))
    (args.output / "benchmark.jsonl").write_text("".join(v.encode(row) + "\n" for row in rows), encoding="utf-8")
    print(f"Measured {len(source.nodes)} tree nodes, {len(source.dbus)} D-Bus objects and {len(rows)} questions.")


if __name__ == "__main__":
    main()
