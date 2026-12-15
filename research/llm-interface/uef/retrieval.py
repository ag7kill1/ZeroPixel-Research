#!/usr/bin/env python3
"""Adapted from Pilot-C retriever_v2.py at 3d6f9b7. Stable summation order.

Fixes the Pilot dilution defect: instead of concatenating rewritten keywords into one
long query, each keyword is searched separately and candidates are merged by max score.
Field weights (name vs description) are configurable and frozen before live calls.

This module never sees task truth.
"""
import json
import math
import re
from dataclasses import dataclass, asdict

ACCEL = re.compile(r"&[A-Za-z]|\([^)]*\)|…|\.\.\.|\s+")


def norm(s):
    return ACCEL.sub("", s or "").strip()


def bigrams(s):
    s = s.lower()
    return {s[i:i + 2] for i in range(len(s) - 1)}


@dataclass(frozen=True)
class RetrievalConfig:
    name_weight: float = 2.0
    desc_weight: float = 1.0
    k1: float = 1.2
    b: float = 0.75
    per_term_pool: int = 20
    merge: str = "max"

    def __post_init__(self):
        if self.name_weight <= 0 or self.desc_weight < 0:
            raise ValueError("weights must be positive (desc may be zero)")
        if self.merge not in ("max", "sum"):
            raise ValueError("merge must be max or sum")
        if self.per_term_pool < 1:
            raise ValueError("per_term_pool must be positive")

    def as_dict(self):
        return asdict(self)

    def digest_input(self):
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))


class WeightedIndex:
    def __init__(self, records, config):
        self.records = records
        self.cfg = config
        self.tfs = []
        self.dls = []
        for r in records:
            tf = {}
            for t in bigrams(norm(r.get("name"))):
                tf[t] = tf.get(t, 0.0) + config.name_weight
            for t in bigrams(norm(r.get("description"))):
                tf[t] = tf.get(t, 0.0) + config.desc_weight
            self.tfs.append(tf)
            self.dls.append(sum(tf.values()))
        self.avgdl = (sum(self.dls) / len(self.dls)) if self.dls else 0.0
        df = {}
        for tf in self.tfs:
            for t in tf:
                df[t] = df.get(t, 0) + 1
        n = len(self.tfs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def score(self, query, i):
        tf, dl = self.tfs[i], self.dls[i]
        total = 0.0
        for t in sorted(bigrams(norm(query))):
            f = tf.get(t, 0.0)
            if not f:
                continue
            total += self.idf.get(t, 0.0) * (f * (self.cfg.k1 + 1)) / (
                f + self.cfg.k1 * (1 - self.cfg.b + self.cfg.b * dl / (self.avgdl or 1)))
        return total

    def per_term(self, term, pool=None, limit=None):
        idxs = pool if pool is not None else range(len(self.records))
        scored = [(self.score(term, i), i) for i in idxs]
        scored = [x for x in scored if x[0] > 0]
        scored.sort(key=lambda t: (-t[0], t[1]))
        return scored[: (limit or self.cfg.per_term_pool)]

    def search(self, terms, k, pool=None):
        """Search each term separately, then merge (max or sum) and take top-k."""
        merged = {}
        for term in terms:
            for score, i in self.per_term(term, pool):
                merged[i] = max(merged.get(i, 0.0), score) if self.cfg.merge == "max" \
                    else merged.get(i, 0.0) + score
        ranked = sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))
        return [(score, i) for i, score in ranked[:k]]
