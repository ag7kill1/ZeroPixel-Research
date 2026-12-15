"""Offline baseline acceptance. Run from the public snapshot, never in a live session."""
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Only child interpreters running the four archived suites see this module.
# No authorization, network, or live command can be used with the mock clock.
CLOCK = """
import datetime, time, socket, sys, os
if '--live' in sys.argv or 'live' in sys.argv:
    os._exit(91)
def offline(*args, **kwargs):
    raise RuntimeError('offline replay')
socket.socket.connect = socket.create_connection = offline
fixed = datetime.datetime(2026, 12, 12, 12, tzinfo=datetime.timezone.utc)
class Clock(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(fixed.timestamp(), tz)
datetime.datetime = Clock
time.time = fixed.timestamp
"""


def load(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def check(ok, name):
    if not ok:
        raise ValueError(name)


def history(research):
    pilots = load(research / "llm-interface/verification/history.json")
    before = after = total = t08 = 0
    for suffix in ("", "-b", "-c"):
        path = research / ("zp-exp-004a-pilot" + suffix)
        s = load(path / "results/live_summary.json")
        for row in s.get("rows", s.get("tasks")):
            total += row["chosen_ok"]
            if row["task_id"] == "T08":
                t08 += 1
                before += row["chosen_ok"]
                after += row["chosen"] == "0.0.10.3.0.0.0.8"
    delta = load(research / "uef-acceptance/sensitivity.json")
    check((t08, before, after, total, pilots["units"]) ==
          tuple(delta[k] for k in ("t08_units", "t08_original_correct", "t08_corrected_correct",
                                   "correct", "units")), "T08 sensitivity")
    print("T08 sensitivity", before, after, "of", t08, "original total", total)

    b = research / "zp-exp-004b"
    smoke = research / "uef-live-smoke"
    calls = rows(b / "results/live_calls.csv")
    check(calls == rows(smoke / "evidence/exp004b_live_calls.csv"), "replay input")
    summary = load(b / "results/live_summary.json")
    truth = load(b / "tasks_truth.json")
    planned = Counter((group, task) for group in ("D0", "D1", "D1L", "D2") for task in truth)
    units = summary["rows"]
    check(Counter((r["group"], r["task_id"]) for r in units) == planned, "004B plan")
    expected = Counter({("RW", t): 1 for t in truth})
    for r in units:
        t, group = r["task_id"], r["group"]
        expected[group, t] += r["steps"]
        acc = truth[t]["acceptable_paths"]
        check((r["chosen"] in acc) == r["chosen_ok"], "004B path")
        check((not acc and r["outcome"] in ("null", "abstain")) == r["refused_negative"],
              "004B historical refusal")
    check(expected == Counter((c["group"], c["task_id"]) for c in calls), "004B attempts")
    check(all(int(c["hit"]) + int(c["miss"]) == int(c["prompt"]) for c in calls), "cache")
    for group, metrics in summary["metrics"].items():
        subset = [r for r in units if r["group"] == group]
        check(all(sum(r[k] for r in subset) == metrics[k] for k in
                  ("chosen_ok", "proactive", "recovery", "initial_recall", "final_recall")), group)
        refused = sum(r["refused_negative"] for r in subset)
        check(metrics["negative_refused"] == f"{refused}/2", group)
        print(group, metrics["chosen_ok"], "/10 positive,", refused, "/2 negative")
    cost = sum(Decimal(c["miss"]) * Decimal("2.40") + Decimal(c["hit"]) * Decimal(".048")
               + Decimal(c["completion"]) * Decimal("9.60") for c in calls) / 1_000_000
    tokens = sum(int(c["prompt"]) + int(c["completion"]) for c in calls)
    check(len(calls) == summary["calls"] == 63 and
          tokens == summary["tokens"]["total_tokens"]["reported_sum"] and
          cost == Decimal(summary["billing"]["estimated_known_cost"]), "004B usage")
    print("004B", len(units), len(calls), tokens, cost)
    share = load(smoke / "evidence/share.json")
    score = load(smoke / "evidence/score.json")
    data = json.dumps(share["events"], ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode()
    check(hashlib.sha256(data).hexdigest() == share["events_sha256"], "share digest")
    check(all(share[k] == score[k] for k in ("ledger", "manifest", "usage", "complete")), "score")
    attempt, = [e for e in share["events"] if e["event"] == "attempt_finished"]
    check(attempt["http_status"] == 200 and attempt["total_tokens"] ==
          attempt["prompt_tokens"] + attempt["completion_tokens"] == 243, "smoke")
    charge = (Decimal("2.40") * attempt["prompt_cache_miss_tokens"] +
              Decimal(".048") * attempt["prompt_cache_hit_tokens"] +
              Decimal("9.60") * attempt["completion_tokens"]) / 1_000_000
    check(charge == Decimal(score["usage"]["estimated_total"]), "smoke fee")
    print("UEF live archive", attempt["total_tokens"], charge)


def verify(tmp):
    research = tmp / "research"
    for name in SUITES + ["zp-exp-001", "zp-exp-003", "uef-live-smoke"]:
        shutil.copytree(ROOT / "research" / name, research / name,
                        ignore=shutil.ignore_patterns("__pycache__", "local-runs"))
    clock = tmp / "testing"
    clock.mkdir()
    (clock / "sitecustomize.py").write_text(CLOCK, encoding="utf8")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONHASHSEED="0",
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("DEEPSEEK_API_KEY", None)

    def run(folder, *args):
        local = env.copy()
        if folder.startswith("zp-exp-004"):
            local["PYTHONPATH"] = str(clock)
        r = subprocess.run([sys.executable, "-B", *args], cwd=research / folder,
                           env=local, encoding="utf8", capture_output=True)
        if r.returncode:
            sys.stderr.write(r.stdout[-1200:] + r.stderr[-2200:])
            raise RuntimeError(f"{folder} {args} exit {r.returncode}")
        if "unittest" in args:
            print(folder, next(s for s in r.stderr.splitlines() if s.startswith("Ran ")), flush=True)

    for folder in SUITES:
        run(folder, "-m", "unittest", "discover", "-s", "tests")
    history(research)
    for folder in SUITES:
        if folder.startswith("zp-exp-004"):
            for mode in ("mock", "dry-run"):
                run(folder, "pilot.py" if folder.endswith("pilot") else "experiment.py", mode,
                    "--config", "config.example.json", "--output", mode)
                if mode == "dry-run":
                    plan = load(research / folder / mode / "plan.json")
                    check(plan.get("status", "completed") == "completed", "incomplete dry run")
            print(folder, "dry-run + mock OK")
    run("uef-live-smoke", "replay.py")
    check(load(research / "uef-live-smoke/replay_summary.json") ==
          load(ROOT / "research/uef-live-smoke/replay_summary.json"), "budget replay")
    run("uef-live-smoke", "smoke.py", "--output", "offline")
    lib = "llm-interface"
    run(lib, "-m", "uef", "freeze", "fixtures/spec.json", "fixtures/truth.json",
        "fixtures/responses.json", "plan.json")
    for mode in ("mock", "dry-run"):
        run(lib, "-m", "uef", "run", mode, "plan.json", "fixtures/responses.json", mode)
        run(lib, "-m", "uef", "score", "plan.json", mode, "fixtures/truth.json", mode + ".json")
        run(lib, "-m", "uef", "export", "plan.json", mode, mode + "-share.json")
        run(lib, "../uef-acceptance/verify.py", "--plan", "plan.json", "--truth", "fixtures/truth.json",
            "--events", mode + "/events.jsonl", "--seal", mode + "/seal.json",
            "--score", mode + ".json", "--share", mode + "-share.json")
    print("UEF score, export, independent audit, offline smoke and budget replay OK", flush=True)
    measurements(research, run)


SUITES = ["llm-interface", "uef-acceptance", "zp-exp-002", "zp-exp-002b", "zp-exp-003b",
          "zp-exp-004a-pilot", "zp-exp-004a-pilot-b", "zp-exp-004a-pilot-c", "zp-exp-004b"]


def measurements(research, run):
    def stable(value):
        if isinstance(value, dict):
            ignore = {"environment", "milliseconds", "median_ms", "source_sha256_compact",
                      "python", "system"}
            return {k: stable(v) for k, v in value.items() if k not in ignore}
        if isinstance(value, list):
            return [stable(v) for v in value]
        return value

    for folder, script in (("zp-exp-002", "measure.py"), ("zp-exp-002b", "run.py")):
        run(folder, "scripts/" + script, "--output", "offline-check")
        name = "comparison.json" if folder.endswith("2") else "summary.json"
        current = load(research / folder / "offline-check" / name)
        old = load(research / folder / "results" / name)
        check(stable(current) == stable(old), folder + " score drift")
        print(folder, "scores match excluding environment, timing and source hashes")
        if folder.endswith("2"):
            print("views", [(k, v.get("bytes")) for k,v in current["views"].items()])
    for folder, script, results in (("zp-exp-003", "offline_eval.py", "results"),
                                     ("zp-exp-003b", "corrected_eval.py", "results/fixed_v1")):
        for action in ("run", "budget", "corrupt"):
            run(folder, "scripts/" + script, action)
        compare_csv(research, folder, results)

    # Reproduce the superseded pre-fix evaluator from its own privacy-reviewed commit.
    folder = "zp-exp-003b"
    for name in ("corrected_eval.py", "retrieval.py"):
        path = Path(folder, "scripts", name)
        shutil.copyfile(ROOT / "experiments/pre_fix" / name, research / path)
    for action in ("run", "budget", "corrupt"):
        run(folder, "scripts/corrected_eval.py", action)
    compare_csv(research, folder, "results")


def compare_csv(research, folder, results):
    files = sorted((ROOT / "research" / folder / results).glob("*.csv"))
    check(len(files) == 3, "missing CSV")
    for original in files:
        f = research / folder / results / original.name
        old, new = rows(original), rows(f)
        check(len(old) == len(new), f.name)
        diff = Counter(k for a, b in zip(old, new) for k in a if a[k] != b[k])
        print(folder, results, f.name, len(old), dict(diff))
        if folder == "zp-exp-003" and f.name == "retrieval.csv":
            check(diff == {"bytes": 27, "cum_bytes": 27, "top1_score": 69}, "known EXP-003 drift")
        else:
            check(old == new, f.name)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="zp-baseline-") as folder:
        verify(Path(folder))
