#!/usr/bin/env python3
"""ZP-EXP-003: BM25 retrieval baseline over a frozen AT-SPI tree (no LLM).

Design choices, frozen before measurement:
  * terms = character bigrams of normalised label/description (CJK without a tokenizer)
  * BM25(k1=1.2, b=0.75); label bigrams indexed twice, description once
  * refusal rule = "no query bigram occurs in the best candidate" -> report unsupported
  * top-k = 5 for retrieval groups
This is a deliberately plain IR baseline; no per-task tuning, no truth leakage.
"""
import math
import re

ACCEL = re.compile(r'&[A-Za-z]|\([^)]*\)|…|\.\.\.|\s+')


def norm(s):
    return ACCEL.sub('', s or '').strip()


def bigrams(s):
    s = s.lower()
    return {s[i:i + 2] for i in range(len(s) - 1)}


class BM25:
    def __init__(self, docs, k1=1.2, b=0.75):
        """docs: list of (nodes, term_multiset)"""
        self.k1, self.b = k1, b
        self.nodes = [d[0] for d in docs]
        self.tfs = [d[1] for d in docs]
        self.dls = [sum(tf.values()) for tf in self.tfs]
        self.avgdl = (sum(self.dls) / len(self.dls)) if self.dls else 0.0
        df = {}
        for tf in self.tfs:
            for t in tf:
                df[t] = df.get(t, 0) + 1
        n = len(self.docs) if hasattr(self, 'docs') else len(self.tfs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    @classmethod
    def from_records(cls, recs):
        docs = []
        for r in recs:
            tf = {}
            for t in bigrams(norm(r.get('name'))):
                tf[t] = tf.get(t, 0) + 2
            for t in bigrams(norm(r.get('description'))):
                tf[t] = tf.get(t, 0) + 1
            docs.append((r, tf))
        return cls(docs)

    def score(self, q_terms, i):
        tf, dl = self.tfs[i], self.dls[i]
        s = 0.0
        for t in q_terms:
            f = tf.get(t, 0)
            if not f:
                continue
            s += self.idf.get(t, 0.0) * (f * (self.k1 + 1)) / (
                f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
        return s

    def search(self, query, k=5, pool_idx=None):
        q = bigrams(norm(query))
        idxs = pool_idx if pool_idx is not None else range(len(self.nodes))
        scored = [(self.score(q, i), i) for i in idxs]
        scored.sort(key=lambda t: (-t[0], t[1]))
        return q, scored[:k]
