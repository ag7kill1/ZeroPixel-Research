"""Unwired research contracts. No implementation, persistence or authority to execute."""
from typing import Protocol


class ExpertIndex(Protocol):
    def route(self, scope, intent, index_version, budget): ...


class ProgressiveMemory(Protocol):
    def read(self, scope, as_of, version): ...
    def propose(self, evidence_refs, prior_version): ...


class IncidentalLearning(Protocol):
    def observe(self, exposed_refs, used_refs, step): ...


class CLP(Protocol):
    def propose_probe(self, public_state, remaining): ...
