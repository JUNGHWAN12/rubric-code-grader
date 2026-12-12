"""Command-line entry point for the research grader."""

import argparse
import json
from pathlib import Path
import subprocess

from app.config import bundle_hash, load_bundle, worker_spec
from app.grading.preprocess import preprocess
from app.grading.runner import run_answer


def main():
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="group", required=True)
    spec = commands.add_parser("spec")
    spec.add_argument("action", choices=["export"])
    test = commands.add_parser("test")
    test.add_argument("action", choices=["run"])
    test.add_argument("--task", required=True, choices=["T1", "T2", "T3", "T4"])
    source = test.add_mutually_exclusive_group(required=True)
    source.add_argument("--reference", action="store_true")
    source.add_argument("--code", type=Path, help="가상 답안 Python 파일")
    args = parser.parse_args()
    root = Path.cwd()
    try:
        bundle = load_bundle(root)
        if args.group == "spec":
            document = worker_spec(bundle)
            target = root / "worker/src/spec.json"
            target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(target, document["spec_hash"])
        else:
            card = bundle["tasks"][args.task]
            code = card["reference"] if args.reference else args.code.read_text(encoding="utf-8")
            checked = preprocess(args.task, code, "")
            report = {
                "task": args.task,
                "bundle_hash": bundle_hash(bundle),
                "forbidden_calls": checked.forbidden_calls,
                **run_answer(code, card),
            }
            print(json.dumps(report, ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
