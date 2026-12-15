#!/usr/bin/env python3
"""ZP-EXP-004B: DDP engine reused from Pilot-C (D2 uses the C0 free-decision mode).

C0  free DDP (action only)
C1  same call must also state evidence sufficiency
C2  C1 + local structural validation; selecting a pure container is rejected with
    structural feedback and the model may decide again

The engine never reads truth or the environment class. It only sees the frozen
observation list handed to it.
"""
import json
import re

ACTIONS = ("select", "search", "expand", "abstain")
SUFFICIENCY = ("sufficient", "insufficient", "uncertain")
MAX_TERMS, MAX_TERM_CHARS = 3, 20

RULES = {
    "C0": (
        "你是界面入口选择器，只能通过结构化决策获取非像素信息。可用动作：\n"
        'select {"action":"select","id":"..."} 选择已观察节点；\n'
        'search {"action":"search","query":["1-3 个短词"]} 请求新的只读检索；\n'
        'expand {"action":"expand","id":"..."} 读取该节点的直接子节点；\n'
        'abstain {"action":"abstain"} 无法确定时放弃。\n'
        "只能引用 evidence 中的 id；search 不得重复；expand 不得重复。只输出 JSON。"
    ),
    "C1": (
        "你是界面入口选择器，只能通过结构化决策获取非像素信息。每次回答必须先判断"
        "当前证据是否足以完成任务，再给出下一步决策：\n"
        '{"sufficiency":"sufficient|insufficient|uncertain",'
        '"missing_information":"简短描述","action":"select|search|expand|abstain", ...}\n'
        "action 为 select/expand 时附 id，为 search 时附 query（1-3 个短词）。\n"
        "只能引用 evidence 中的 id；search 不得重复；expand 不得重复。只输出 JSON。"
    ),
}
RULES["C2"] = RULES["C1"]

CONTAINER_ROLES = {"popup menu", "menu bar", "filler", "panel", "split pane", "layered pane",
                   "tool bar", "list", "tree", "table", "unknown", "scroll bar", "separator"}


def view(node, children_count):
    return {"id": node["path"], "name": node.get("name") or "", "role": node["role"],
            "module": node.get("module"), "children": children_count}


def parse(text):
    if not text:
        return None, "empty_output"
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not m:
        return None, "no_json"
    try:
        payload = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None, "bad_json"
    return (payload, None) if isinstance(payload, dict) else (None, "not_object")


def classify(node):
    """Terminal entry vs pure container. Navigation menus with an action are allowed."""
    actions = node.get("actions") or []
    if node.get("role") in CONTAINER_ROLES and not actions:
        return "container"
    if not actions and (node.get("children") or 0) > 0:
        return "container"
    return "actionable"


def validate(payload, state, group):
    if not isinstance(payload, dict):
        return None, "not_object"
    if group in ("C1", "C2"):
        if payload.get("sufficiency") not in SUFFICIENCY:
            return None, "bad_sufficiency"
        missing = payload.get("missing_information", "")
        if not isinstance(missing, str) or len(missing) > 120:
            return None, "bad_missing_information"
    action = payload.get("action")
    if action not in ACTIONS:
        return None, "unknown_action"
    if action in ("select", "expand"):
        node_id = payload.get("id")
        if not isinstance(node_id, str) or node_id not in state.observed:
            return None, "unobserved_id"
        if action == "expand" and node_id in state.expanded:
            return None, "duplicate_expand"
        return {"action": action, "id": node_id,
                "sufficiency": payload.get("sufficiency"),
                "missing_information": payload.get("missing_information")}, None
    if action == "search":
        query = payload.get("query")
        if not isinstance(query, list) or not 1 <= len(query) <= MAX_TERMS:
            return None, "bad_query_shape"
        cleaned = []
        for t in query:
            if not isinstance(t, str) or not t.strip() or len(t) > MAX_TERM_CHARS:
                return None, "bad_query_term"
            cleaned.append(t.strip())
        if tuple(sorted(cleaned)) in state.searched:
            return None, "duplicate_search"
        return {"action": action, "query": cleaned,
                "sufficiency": payload.get("sufficiency"),
                "missing_information": payload.get("missing_information")}, None
    return {"action": "abstain", "sufficiency": payload.get("sufficiency"),
            "missing_information": payload.get("missing_information")}, None


class State:
    def __init__(self, unit, group, observed, max_steps=3, max_extra=2, initial_terms=()):
        self.unit = unit
        self.group = group
        self.observed = observed
        self.max_steps, self.max_extra = max_steps, max_extra
        self.expanded = set()
        # Initial retrieval terms are pre-seeded so re-searching them counts as a duplicate.
        self.searched = {tuple(sorted(t)) for t in initial_terms if t}
        self.history, self.transitions = [], []
        self.steps = self.extra = self.invalid = self.rejections = 0
        self.reports = []
        self.chosen = None
        self.outcome = None
        self._seen_terms = set()


def run(session, state, index, by_path, children, append, call):
    """Drive one unit. `call(session)` returns (result, text)."""
    while state.steps < state.max_steps:
        state.steps += 1
        result, text = call(session, state)
        if result is not None and result.error:
            state.outcome = "api_error:" + str(result.error)
            state.transitions.append({"step": state.steps, "outcome": state.outcome})
            return state
        if result is not None and getattr(result, "finish_reason", None) == "length":
            state.outcome = "truncated"
            state.transitions.append({"step": state.steps, "outcome": "truncated"})
            return state
        payload, perr = parse(text)
        decision, verr = (None, perr) if payload is None else validate(payload, state, state.group)
        if decision is None:
            state.invalid += 1
            state.outcome = "invalid_decision:" + (verr or "unknown")
            state.transitions.append({"step": state.steps, "outcome": state.outcome})
            return state
        append("assistant", text)
        state.history.append(decision)
        state.reports.append(decision.get("sufficiency"))
        action = decision["action"]

        if action == "select":
            node = state.observed[decision["id"]]
            if state.group == "C2" and classify(node) == "container":
                state.rejections += 1
                feedback = {"structural_feedback": "该节点是容器，缺少终端操作能力；"
                                                  "请改用 expand 展开它，或选择可操作入口"}
                append("user", json.dumps(feedback, ensure_ascii=False))
                state.transitions.append({"step": state.steps, "action": "select_rejected",
                                          "id": decision["id"]})
                continue
            state.chosen = decision["id"]
            state.outcome = "select"
            state.transitions.append({"step": state.steps, "action": "select", "id": decision["id"]})
            return state
        if action == "abstain":
            state.outcome = "abstain"
            state.transitions.append({"step": state.steps, "action": "abstain"})
            return state
        if state.extra >= state.max_extra:
            state.invalid += 1
            state.outcome = "extra_budget_exceeded"
            state.transitions.append({"step": state.steps, "outcome": state.outcome})
            return state

        if action == "search":
            state.searched.add(tuple(sorted(decision["query"])))
            state.extra += 1
            new = []
            for _, i in index.search(decision["query"], 5):
                node = index.records[i]
                if node["path"] not in state.observed:
                    v = view(node, len(children.get(node["path"], [])))
                    state.observed[node["path"]] = v
                    new.append(v)
            state.transitions.append({"step": state.steps, "action": "search",
                                      "query": decision["query"], "new": len(new)})
            append("user", json.dumps({"action_result": "search", "new_evidence": new}, ensure_ascii=False))
        else:
            node_id = decision["id"]
            state.expanded.add(node_id)
            state.extra += 1
            new = []
            for child in children.get(node_id, []):
                if child not in state.observed:
                    node = by_path[child]
                    v = view(node, len(children.get(child, [])))
                    state.observed[child] = v
                    new.append(v)
            state.transitions.append({"step": state.steps, "action": "expand",
                                      "id": node_id, "new": len(new)})
            append("user", json.dumps({"action_result": "expand", "parent": node_id,
                                       "new_evidence": new}, ensure_ascii=False))
    state.outcome = "step_limit"
    state.transitions.append({"step": state.steps, "outcome": "step_limit"})
    return state
