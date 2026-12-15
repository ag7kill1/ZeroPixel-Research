"""Post-run scoring only. No reference data enters engine or adapter."""
from collections import Counter
from decimal import Decimal

from .common import digest, selected
from .ledger import replay


class IndependentEvaluator:
    def score(self, manifest, directory, truth, *, recover=False):
        data = replay(manifest, directory, recover)
        if digest(truth) != manifest.data["truth"]:
            raise ValueError("truth hash mismatch")
        rows, groups = [], {}
        spec = manifest.data["spec"]
        acquired = Counter(e["unit"] for e in data["events"] if e["event"] == "acquired")
        requested = Counter(e["unit"] for e in data["events"] if e["event"] == "proposal"
                            and e["action"] in ("expand", "search"))
        for unit in spec["units"]:
            uid, task = unit["id"], unit["task"]
            accepted = set(truth[task]["acceptable"])
            result = data["finished"].get(uid, {})
            status = result.get("outcome", "interrupted" if uid in data["opened"] else "not_run")
            ok = selected(result.get("chosen"), accepted)
            rejected = not accepted and status == "abstain"
            initial, final = data["initial"].get(uid), data["seen"].get(uid)
            row = dict(unit=uid, task=task, group=unit["group"], env=unit["env"],
                       outcome=status, correct=ok or rejected, chosen_ok=ok, correct_refusal=rejected,
                       acquisition_requests=requested[uid], acquisitions=acquired[uid],
                       initial_hit=None if initial is None else bool(initial & accepted),
                       final_hit=None if initial is None else bool(final & accepted),
                       verified_gui_success=None)
            rows.append(row)
            groups.setdefault(unit["group"], Counter()).update(
                planned=1, finished=int(bool(result)), correct=int(row["correct"]),
                positive=int(bool(accepted)), correct_selection=int(ok),
                acquisition_requests=requested[uid], acquisitions=acquired[uid],
                correct_refusal=int(rejected), initial_hits=int(row["initial_hit"] is True),
                initial_observed=int(initial is not None), final_hits=int(row["final_hit"] is True),
                invalid=int(status in {"invalid_action", "unobserved_id", "bad_query_shape",
                                       "duplicate_search", "duplicate_expand", "bad_sufficiency"}))
        for group in groups.values():
            group["accuracy_all_planned"] = group["correct"] / group["planned"]
            group["initial_recall_positive"] = (group["initial_hits"] / group["positive"]
                                                 if group["positive"] else None)
            group["final_recall_positive"] = (group["final_hits"] / group["positive"]
                                               if group["positive"] else None)
        money = data["money"]
        prompt = money["tokens"]["prompt_tokens"]
        completion = money["tokens"]["completion_tokens"]
        all_miss = None
        if (money["attempts"] and not money["cost_unknown"]
                and prompt["reported"] == completion["reported"] == money["attempts"]):
            prices = spec["pricing"]
            all_miss = str((Decimal(prices["uncached_input_per_million"]) * prompt["reported_sum"]
                            + Decimal(prices["output_per_million"]) * completion["reported_sum"]) / 1_000_000)
        return dict(version="uef-0.1", mode=data["events"][0]["mode"], ledger=data["ledger"],
                    manifest=manifest.sha, complete=data["complete"], error=data["error"],
                    planned=len(rows), finished=len(data["finished"]), groups=groups,
                    outcomes=Counter(r["outcome"] for r in rows), rows=rows,
                    usage=money, standalone=data["standalone"], all_miss_estimate=all_miss,
                    currency=spec["pricing"]["currency"], cost_per_verified_gui_success=None)
