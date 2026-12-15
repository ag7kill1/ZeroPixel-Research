"""Caller-managed context scoped to one task and experimental group."""

from dataclasses import asdict, dataclass
from uuid import uuid4

from .adapter import canonical_messages, json_bytes
from .usage import safe_id


@dataclass(frozen=True)
class Memory:
    kind: str
    source: str
    version: str
    text: str

    def __post_init__(self):
        if self.kind not in ("ordinary", "expert") or not safe_id(self.source) or not safe_id(self.version):
            raise ValueError("Memory needs a kind, source and version")
        if not isinstance(self.text, str):
            raise ValueError("Memory must be text")


class Session:
    def __init__(self, run_id, group_id, task_id):
        if not all(safe_id(label) for label in (run_id, group_id, task_id)):
            raise ValueError("Invalid experiment identifier")
        self.run_id, self.group_id, self.task_id = run_id, group_id, task_id
        self.reset()

    def reset(self):
        self.session_id = uuid4().hex
        self._history = []
        self._memory = []

    def append(self, role, content):
        self._history.extend(canonical_messages([{"role": role, "content": content}]))

    def inject(self, memory):
        if not isinstance(memory, Memory):
            raise ValueError("Explicit versioned Memory required")
        self._memory.append(memory)

    @property
    def messages(self):
        memories = [{"role": "system", "content": json_bytes({"memory": asdict(memory)}).decode("utf-8")}
                    for memory in self._memory]
        return memories + [entry.copy() for entry in self._history]

    @property
    def identifiers(self):
        return {"group_id": self.group_id, "task_id": self.task_id, "session_id": self.session_id}


class SessionManager:
    def __init__(self, run_id):
        self.run_id = run_id

    def start(self, group_id, task_id):
        return Session(self.run_id, group_id, task_id)
