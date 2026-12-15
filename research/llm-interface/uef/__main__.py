"""Offline CLI. Live adapters are an explicit Python integration only."""
import argparse
from pathlib import Path

from .common import read, save
from .engine import DecisionEngine
from .evaluate import IndependentEvaluator
from .ledger import export
from .manifest import ExperimentManifest


def main():
    parser = argparse.ArgumentParser()
    cmd = parser.add_subparsers(dest="action", required=True)
    freeze = cmd.add_parser("freeze")
    freeze.add_argument("spec")
    freeze.add_argument("truth")
    freeze.add_argument("responses")
    freeze.add_argument("output")
    run = cmd.add_parser("run")
    run.add_argument("mode", choices=("mock", "dry-run"))
    run.add_argument("manifest")
    run.add_argument("responses")
    run.add_argument("directory")
    run.add_argument("--resume", type=Path, help="stopped offline ledger at a clean unit boundary")
    for name in ("score", "export"):
        sub = cmd.add_parser(name)
        sub.add_argument("manifest")
        sub.add_argument("directory")
        if name == "score":
            sub.add_argument("truth")
        sub.add_argument("output")
        sub.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    if args.action == "freeze":
        m = ExperimentManifest.freeze(read(args.spec), read(args.truth), read(args.responses))
        m.write(args.output)
        print(m.sha)
        return 0
    m = ExperimentManifest.load(args.manifest)
    if args.action == "run":
        ok = DecisionEngine(m, args.mode, Path(args.directory), responses=read(args.responses),
                            resume=args.resume).run()
        return 0 if ok else 1
    if args.action == "export":
        export(m, args.directory, args.output, args.recover)
    else:
        report = IndependentEvaluator().score(m, args.directory, read(args.truth), recover=args.recover)
        save(args.output, report)
        print("finished", report["finished"], "/", report["planned"], report["outcomes"])
        return 0 if report["complete"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
