"""One authorized snapshot; all retrieval routes operate on its permitted projection."""
from collections import defaultdict

from .common import canonical, digest
from .manifest import identifier
from .retrieval import RetrievalConfig, WeightedIndex


def capability(node):
    actions = node.get("actions")
    if not isinstance(actions, list):
        return "unknown"
    if any(not isinstance(a, str) or not a.strip() for a in actions):
        return "unknown"
    if not actions:
        return "container" if node["children"] else "no_action"
    if all(a.split(":")[0] == "Show Menu" for a in actions):
        return "navigation"
    return "action_reported"


class ObservationSource:
    def __init__(self, spec):
        self.version = digest(spec["nodes"])
        self.children = defaultdict(list)
        self.nodes, self.access = {}, {}
        for n in spec["nodes"]:
            key = identifier(n["id"])
            access = n.get("access", "available")
            if key in self.access or access not in ("available", "denied", "unobservable"):
                raise ValueError("invalid access or duplicate node")
            self.access[key] = access
            if access == "available":
                self.nodes[key] = n
        for key, n in self.nodes.items():
            if n.get("parent") in self.nodes:
                self.children[n["parent"]].append(key)
        self.index = WeightedIndex(list(self.nodes.values()), RetrievalConfig(**spec["retrieval"]))

    def view(self, key):
        n = self.nodes[key]
        node = {k: n.get(k) for k in ("id", "name", "role", "module", "actions", "enabled")}
        node["children"] = len(self.children[key])
        node["capability"] = capability(node)
        return node

    def lookup(self, key, loaded):
        if key not in self.nodes:
            return self.access.get(key, "unobservable")
        return "loaded" if key in loaded else "deferred"

    def search(self, terms, k, module=None):
        pool = [i for i, n in enumerate(self.index.records) if n.get("module") == module]
        hits = self.index.search(terms, k, pool if module else None)
        if module and not hits:
            hits = self.index.search(terms, k)
            source = "global_fallback"
        else:
            source = "routed" if module else "global"
        return source, [self.index.records[i]["id"] for _, i in hits]

    def observe(self, source, keys, loaded):
        new = []
        for key in keys:
            state = self.lookup(key, loaded)
            if state == "deferred":
                new.append(self.view(key))
                loaded[key] = new[-1]
            elif state != "loaded":
                raise ValueError("initial projection outside authorized scope")
        return dict(source=source, nodes=new, bytes=len(canonical(new)), snapshot=self.version)

    def expand(self, parent, loaded):
        if parent not in loaded or parent not in self.nodes:
            raise ValueError("unobserved parent")
        return self.observe("expand", self.children[parent], loaded)
