"""Read-only views over the ZP-EXP-001 Kate captures."""

import json
import re
from collections import defaultdict

MISSING = object()
CONTEXT_ROLES = {
    "application", "frame", "dialog", "alert", "menu bar", "popup menu",
    "tool bar", "list", "tree", "table", "page tab list",
}
MEANINGFUL_STATES = {"active", "focused", "checked", "selected", "expanded", "editable"}
FIELDS = (
    "name", "role", "objpath", "description", "extents", "interfaces", "parent",
    "text.chars", "text.snippet", "value", "state.enabled", "state.sensitive",
    "state.visible", "state.showing", "state.active", "state.focused",
    "state.selected", "state.checked", "state.expanded", "state.editable",
)
DBUS_FIELDS = ("path", "text", "enabled", "visible", "checkable", "checked", "shortcut", "shortcut_raw")


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def is_error(value):
    return isinstance(value, str) and re.fullmatch(
        r"<(?:\?|(?:role|name)-err|(?:err|text-error):[^>]+)>", value
    ) is not None


def usable_text(value):
    return isinstance(value, str) and bool(value.strip()) and not is_error(value)


def flag_list(value):
    return isinstance(value, list) and all(usable_text(part) for part in value)


def flag(node, name):
    states = node.get("states")
    return name in states if flag_list(states) else MISSING


def nodes_of(tree):
    return {record["path"]: record for record in tree["records"] if "role" in record}


def parent_of(path):
    return path.rpartition(".")[0] or None


def slots(node):
    value = node.get("actions")
    pairs = enumerate(value) if isinstance(value, list) else (value or {}).items()
    return {str(index): item for index, item in pairs if usable_text(item)}


def rectangle(value):
    return isinstance(value, list) and len(value) == 4 and all(type(n) is int for n in value)


def positive_geometry(value):
    return rectangle(value) and min(value[2:]) > 0 and min(value[:2]) > -(2**31)


def ancestors(paths, nodes, parents=parent_of):
    keep = set(paths)
    for path in paths:
        parent = parents(path)
        while parent in nodes and parent not in keep:
            keep.add(parent)
            parent = parents(parent)
    return keep


def visible(tree):
    nodes = nodes_of(tree)
    keep = ancestors({path for path, node in nodes.items() if flag(node, "visible") is True}, nodes)
    return {**tree, "records": [node for path, node in nodes.items() if path in keep]}


def project(node, retained, *, content=True):
    path = node["path"]
    parent = parent_of(path)
    while parent is not None and parent not in retained:
        parent = parent_of(parent)
    result = {"path": path, "parent": parent, "role": node["role"]}
    for key in ("objpath", "name"):
        if usable_text(node.get(key)):
            result[key] = node[key]
    if flag_list(node.get("states")):
        result["states"] = node["states"]
    if positive_geometry(node.get("extents")):
        result["extents"] = node["extents"]
    if content:
        for key in ("description", "value"):
            value = node.get(key)
            if usable_text(value) or isinstance(value, dict) and value:
                result[key] = value
        text = node.get("text")
        if isinstance(text, dict):
            captured = {}
            if type(text.get("chars")) is int:
                captured["chars"] = text["chars"]
            if usable_text(text.get("snippet")):
                if text["snippet"] == node.get("name"):
                    captured["snippet_from_name"] = True
                else:
                    captured["snippet"] = text["snippet"]
            if captured:
                result["text"] = captured
        if actions := slots(node):
            result["actions"] = actions
    return result


def semantic(tree):
    nodes = nodes_of(tree)
    keep = {
        path for path, node in nodes.items()
        if node["role"] in CONTEXT_ROLES
        or any(usable_text(node.get(field)) for field in ("name", "description"))
        or slots(node) or isinstance(node.get("text"), dict) or isinstance(node.get("value"), dict)
        or any(flag(node, state) is True for state in MEANINGFUL_STATES)
    }
    return {
        "app": tree["app"],
        "records": [project(node, keep) for path, node in nodes.items() if path in keep],
    }


def action_oriented(tree):
    nodes = nodes_of(tree)
    targets = {path: slots(node) for path, node in nodes.items() if slots(node)}
    context = ancestors(targets, nodes)
    keep = set(targets) | {
        path for path in context
        if nodes[path]["role"] in CONTEXT_ROLES or usable_text(nodes[path].get("name"))
    }
    operations = []
    for path, actions in targets.items():
        for index, value in actions.items():
            name, separator, binding = value.partition(":")
            operation = {"target": path, "slot": int(index), "name": name}
            if separator:
                operation["binding"] = binding
            operations.append(operation)
    return {
        "app": tree["app"],
        "records": [project(node, keep, content=False) for path, node in nodes.items() if path in keep],
        "operations": operations,
    }


def label_key(label):
    if not usable_text(label):
        return ""
    label = label.strip().rstrip(".…")
    label = re.sub(r"\s*\(&?[A-Za-z]\)$", "", label)
    return " ".join(label.replace("&", "").casefold().split())


def dbus_catalog(dbus):
    return [
        {key: record[key] for key in ("action", *DBUS_FIELDS) if key in record}
        for record in dbus
    ]


def fused(tree, dbus):
    view = semantic(tree)
    view["dbus"] = {
        "service": "org.kde.kate-2", "interface": "org.qtproject.Qt.QAction",
        "objects": dbus_catalog(dbus),
    }
    labels = defaultdict(list)
    for node in view["records"]:
        matches = [action for action in slots(node).values()
                   if action.partition(":")[0] in {"Press", "Toggle", "Show Menu"}]
        label = label_key(node.get("name"))
        if matches and label:
            labels[label].append((node["path"], matches))
    links = []
    for action in dbus:
        shortcut = action.get("shortcut")
        candidates = labels[label_key(action.get("text"))]
        for path, matches in candidates:
            same_binding = usable_text(shortcut) and any(
                a.partition(":")[2].casefold() == shortcut.casefold() for a in matches
            )
            links.append({
                "atspi": path, "dbus": action["action"], "state": "unverified",
                "basis": ["label", "binding"] if same_binding else ["label"],
                "label_candidates": len(candidates),
            })
    view["candidates"] = links
    return view


def task_aware(tree, query, limit=12):
    view = semantic(tree)
    nodes = nodes_of(view)
    terms = set(query.casefold().split())
    ranks = []
    for path, node in nodes.items():
        labels = " ".join(node.get(key, "") for key in ("name", "description")).casefold()
        words = " ".join([node["role"], *slots(node).values()]).casefold()
        score = sum(3 if term in labels else 1 if term in words else 0 for term in terms)
        if score:
            ranks.append((score, path))
    hits = {path for _, path in sorted(ranks, key=lambda item: -item[0])[:limit]}
    context = hits | {path for path, node in nodes.items() if node["parent"] in hits}
    keep = ancestors(context, nodes, lambda path: nodes[path]["parent"])
    return {"app": view["app"], "records": [node for path, node in nodes.items() if path in keep]}


class Evidence:
    """Read facts from the serialized view without consulting the source tree."""

    def __init__(self, view, dbus=None):
        self.nodes = nodes_of(view)
        self.dbus = {item["action"]: item for item in (
            view.get("dbus", {}).get("objects", []) if dbus is None else dbus
        )}
        self.operations = defaultdict(dict)
        for path, node in self.nodes.items():
            self.operations[path] = slots(node)
        for operation in view.get("operations", []):
            action = operation["name"]
            if "binding" in operation:
                action += ":" + operation["binding"]
            self.operations[operation["target"]][str(operation["slot"])] = action

    def fact(self, source, ident, field):
        if source == "dbus":
            return self.dbus.get(ident, {}).get(field, MISSING)
        node = self.nodes.get(ident)
        if node is None:
            return MISSING
        kind, _, part = field.partition(".")
        if kind == "state":
            return flag(node, part)
        if kind == "action":
            return self.operations[ident].get(part, MISSING)
        if field == "parent":
            parent = node.get("parent", parent_of(ident))
            return parent if parent in self.nodes else MISSING
        if kind == "text":
            text = node.get("text") or {}
            if part == "snippet" and text.get("snippet_from_name"):
                return node["name"]
            return text.get(part, MISSING)
        return node.get(field, MISSING)
