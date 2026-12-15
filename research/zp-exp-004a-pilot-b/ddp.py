#!/usr/bin/env python3
"""ZP-EXP-004A-Pilot-B: decision-driven perception (DDP) engine.

The model may emit exactly four structured decisions:
  select  pick an already-observed node
  search  ask for a new short lexical query (read-only)
  expand  ask for the direct children of an observed node (read-only)
  abstain give up explicitly

Rules are identical across groups; only the step/extra-acquisition budget and the
initial candidate cap differ. No GUI action is ever performed. Truth is never visible.
"""
import json
import re

ACTIONS = ("select", "search", "expand", "abstain")
MAX_TERMS = 3
MAX_TERM_CHARS = 20

RULES = (
    "你是界面入口选择器，只能通过结构化决策获取非像素信息。可用动作：\n"
    'select: {"action":"select","id":"<已观察节点 id>"} 选择目标入口；\n'
    'search: {"action":"search","query":["1-3 个短检索词"]} 请求新的只读检索；\n'
    'expand: {"action":"expand","id":"<已观察节点 id>"} 请求该节点的直接子节点；\n'
    'abstain: {"action":"abstain"} 无法确定时明确放弃。\n'
    "只能引用 evidence 中出现的 id。search 的词不超过 3 个、每个不超过 20 字，"
    "不得重复已用过的检索；expand 不得重复展开同一节点。"
    "只输出一个 JSON 对象，不要输出解释或代码块。"
)


def view(node, children_count):
    return {"id": node["path"], "name": node.get("name") or "", "role": node["role"],
            "module": node.get("module"), "children": children_count}


def parse(text):
    if not text:
        return None, "empty_output"
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not match:
        return None, "no_json"
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None, "bad_json"
    if not isinstance(payload, dict):
        return None, "not_object"
    return payload, None


def validate(payload, state, terms_seen):
    """Strict structural validation. Returns (decision, error)."""
    if not isinstance(payload, dict):
        return None, "not_object"
    action = payload.get("action")
    if action not in ACTIONS:
        return None, "unknown_action"
    if action == "select":
        node_id = payload.get("id")
        if not isinstance(node_id, str) or node_id not in state.observed:
            return None, "unobserved_id"
        return {"action": action, "id": node_id}, None
    if action == "expand":
        node_id = payload.get("id")
        if not isinstance(node_id, str) or node_id not in state.observed:
            return None, "unobserved_id"
        if node_id in state.expanded:
            return None, "duplicate_expand"
        return {"action": action, "id": node_id}, None
    if action == "search":
        query = payload.get("query")
        if not isinstance(query, list) or not 1 <= len(query) <= MAX_TERMS:
            return None, "bad_query_shape"
        cleaned = []
        for term in query:
            if not isinstance(term, str):
                return None, "bad_query_type"
            term = term.strip()
            if not term or len(term) > MAX_TERM_CHARS:
                return None, "bad_query_term"
            cleaned.append(term)
        key = tuple(sorted(cleaned))
        if key in state.searched:
            return None, "duplicate_search"
        return {"action": action, "query": cleaned}, None
    return {"action": "abstain"}, None


class State:
    def __init__(self, task_id, group, observed, k, max_steps, max_extra):
        self.task_id = task_id
        self.group = group
        self.observed = observed          # id -> view
        self.k = k
        self.max_steps = max_steps
        self.max_extra = max_extra
        self.expanded = set()
        self.searched = set()
        self.history = []
        self.steps = 0
        self.extra = 0
        self.invalid = 0
        self.loops = 0
        self.terminated = None
        self.chosen = None
        self.transitions = []

    def snapshot(self, action, detail):
        self.transitions.append({"step": self.steps, "action": action, "detail": detail,
                                 "observed": len(self.observed), "extra": self.extra})


def initial_evidence(index, terms, k):
    cands = index.search(terms, k)
    return [(score, index.records[i]["path"]) for score, i in cands]


def run(session, state, index, by_path, children, session_append, call):
    """Drive the DDP loop. `call(session)` returns (result, text)."""
    while state.steps < state.max_steps:
        state.steps += 1
        result, text = call(session)
        payload, perr = parse(text)
        decision, verr = (None, perr) if payload is None else validate(payload, state, None)
        if decision is None:
            state.invalid += 1
            state.terminated = "invalid_decision:" + (verr or "unknown")
            state.snapshot("invalid", verr or "unknown")
            return {"terminated": state.terminated, "chosen": None, "error": verr}
        state.history.append(decision)
        action = decision["action"]
        if action == "select":
            state.chosen = decision["id"]
            state.terminated = "select"
            state.snapshot("select", decision["id"])
            return {"terminated": "select", "chosen": state.chosen, "error": None}
        if action == "abstain":
            state.terminated = "abstain"
            state.snapshot("abstain", "")
            return {"terminated": "abstain", "chosen": None, "error": None}
        if state.extra >= state.max_extra:
            state.invalid += 1
            state.terminated = "extra_budget_exceeded"
            state.snapshot(action, "no_extra_budget")
            return {"terminated": state.terminated, "chosen": None, "error": "extra_budget"}

        if action == "search":
            key = tuple(sorted(decision["query"]))
            state.searched.add(key)
            state.extra += 1
            cands = index.search(decision["query"], state.k)
            new = []
            for _, i in cands:
                node = index.records[i]
                if node["path"] not in state.observed:
                    v = view(node, len(children.get(node["path"], [])))
                    state.observed[node["path"]] = v
                    new.append(v)
            state.snapshot("search", decision["query"])
            session_append("user", json.dumps({"action_result": "search",
                                               "new_evidence": new,
                                               "remaining": {"decisions": state.max_steps - state.steps,
                                                             "extra_acquisitions": state.max_extra - state.extra}},
                                              ensure_ascii=False))
        else:  # expand
            node_id = decision["id"]
            if node_id in state.expanded:
                state.loops += 1
            state.expanded.add(node_id)
            state.extra += 1
            new = []
            for child_path in children.get(node_id, []):
                if child_path not in state.observed:
                    node = by_path[child_path]
                    v = view(node, len(children.get(child_path, [])))
                    state.observed[child_path] = v
                    new.append(v)
            state.snapshot("expand", node_id)
            session_append("user", json.dumps({"action_result": "expand", "parent": node_id,
                                               "new_evidence": new,
                                               "remaining": {"decisions": state.max_steps - state.steps,
                                                             "extra_acquisitions": state.max_extra - state.extra}},
                                              ensure_ascii=False))
    state.terminated = "step_limit"
    state.snapshot("step_limit", "")
    return {"terminated": "step_limit", "chosen": state.chosen, "error": "step_limit"}
