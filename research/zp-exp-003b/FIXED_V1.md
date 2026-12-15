# EXP-003B evaluation repair (fixed_v1)

Base: PR #5, commit 63364d13d81fc41b5b7623d16d2eaba8057d9074.

This patch is a code repair, not a new measured experiment. Original reports and results remain historical and are not overwritten. No LLM calls or GUI actions were performed by the reviewer.

## Changes

- Match lexical routing against Chinese category labels; abstain on zero overlap and fall back to global retrieval on empty routed results. Category-to-module references remain manually configured, not learned.
- Resolve menu ancestry structurally rather than from a hard-coded path.
- Score structured IDs (including R0); ambiguous cases require the correct first candidate. No-candidate negative scores are only a retrieval proxy, not a model refusal.
- Reset candidates per task; exclude zero-score candidates; use fresh projected records on validated memory hits.
- Enforce serialized index budgets and report actual allocation, including zero.
- Use the older EXP-003 queries to populate corruption-test memory; do not preload the evaluation queries. Semantic correctness is still not guaranteed by structural checks.
- Compare identical eight-field snapshot projections using canonical serialization. Version deltas with base and target hashes, and include data for added nodes.
- Add regression fixtures for memory hits, isolation, stale references, ambiguity, budgets, routing and state reconstruction.

## Verification

The GitHub connector accepted the source changes. The review environment cannot resolve github.com for cloning, so the actual Python suite and experiment rerun are **pending**, not passed. Run these commands on a checkout of this branch:

```bash
cd research/zp-exp-003b
python3 tests/test_corrected.py
python3 scripts/corrected_eval.py run
python3 scripts/corrected_eval.py budget
python3 scripts/corrected_eval.py corrupt
```

New CSV/JSON output is isolated under `results/fixed_v1/`. Save the test log and corrected measurements there; update the report with a clearly versioned addendum. Do not rerun task builders or alter frozen observations. The v2 queries have already been inspected during review: treat reruns as diagnostic, not untouched holdout evidence. No claims of token savings, task success, or LLM learning are permitted.

## Next gate

Only after the regression suite and independent rerun pass, proceed to a separately versioned, authorized text-only model adapter. Do not call paid APIs without explicit permission, and do not fabricate usage. The existing stub is intentionally unchanged.
