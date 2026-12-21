"""Command-line entry point for the research grader."""

import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from app.answers import import_answers, split_answers
from app.answers.check import prepare, read_fixtures, replay, summarize
from app.config import bundle_hash, load_bundle, worker_spec
from app.db import DEFAULT_DB
from app.grading.batch import run_tests
from app.grading.preprocess import preprocess
from app.grading.runner import run_answer
from app.grading.runtime import IMAGE, RUNTIME, build_image
from app.grading.timing import timing_summary
from app.judges.batch import run_judgments
from app.judges.client import MODELS, WorkerClient
from app.research.analysis import export_analysis
from app.research.export import export_tests
from app.research.locking import active_lock, freeze
from app.research.thresholds import DEFAULT_CUTOFFS, DEFAULT_GATES, threshold_table, write_table


def main():
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="group", required=True)
    image = commands.add_parser("image", help="격리 실행기 이미지 준비")
    image.add_argument("action", choices=["build"])
    judge = commands.add_parser("judge", help="가상 답안 일괄 판정")
    batch = judge.add_subparsers(dest="action", required=True).add_parser("run")
    batch.add_argument("--split", required=True, choices=["dev", "validation"])
    batch.add_argument("--runs", required=True, type=int, help="목표 회차 수. 완료한 회차는 재사용")
    batch.add_argument("--model", action="append", choices=MODELS, help="반복 지정 가능. 잠금 후에는 고정한 모델만 허용")
    batch.add_argument("--dry-run", action="store_true", help="Worker 호출 없이 남은 작업 수 확인")
    thresholds = commands.add_parser("thresholds", help="개발용 임계값 비교")
    table = thresholds.add_subparsers(dest="action", required=True).add_parser("table")
    table.add_argument("--split", choices=["dev"], default="dev")
    table.add_argument("--gate", action="append", type=float, help="관문 임계값. 반복 지정 가능")
    table.add_argument("--threshold", action="append", type=float, help="항목 임계값. 반복 지정 가능")
    table.add_argument("--target-accuracy", type=float, help="목표 정확도")
    table.add_argument("--target-coverage", type=float, help="목표 자동 처리 비율")
    table.add_argument("--csv", type=Path, help="새 집계 파일")
    lock = commands.add_parser("lock", help="검증 전 v1.1 설정 고정")
    lock.add_argument("--thresholds", type=Path, help="모델별 G와 Q1~Q4 임계값 JSON")
    lock.add_argument("--worker-version", help="배포한 Worker의 40자리 Git 커밋")
    lock.add_argument("--change", help="기존 잠금 변경 사유")
    lock.add_argument("--check", action="store_true", help="현재 설정과 배포된 Worker를 잠금과 대조")
    check = commands.add_parser("check", help="별도 DB에서 공개된 점검용 가상 답안 1,200건 대조")
    checks = check.add_subparsers(dest="action", required=True)
    checks.add_parser("import", help="과제별 원본과 테스트를 확인하고 점검 DB에 등록")
    run = checks.add_parser("run", help="미완료 점검용 답안을 Docker에서 실행하고 대조")
    run.add_argument("--jobs", type=int, default=1, choices=range(1, 9), help="동시 컨테이너 수")
    checks.add_parser("report", help="실행 없이 저장된 결과만 대조")
    answers = commands.add_parser("answers", help="가상 답안 등록 및 분리")
    actions = answers.add_subparsers(dest="action", required=True)
    ingest = actions.add_parser("import", help="CSV 또는 JSONL 파일 등록")
    ingest.add_argument("file", type=Path)
    ingest.add_argument("--split-seed", type=int, help="선택 시 등록과 동시에 분리를 고정")
    split = actions.add_parser("split", help="개발용 30%, 검증용 70% 분리 고정")
    split.add_argument("--seed", type=int, required=True)
    split.add_argument("--preview", action="store_true", help="분리를 고정하지 않고 집계만 확인")
    spec = commands.add_parser("spec")
    spec.add_argument("action", choices=["export"])
    test = commands.add_parser("test")
    test.add_argument("action", choices=["run"])
    test.add_argument("--task", choices=["T1", "T2", "T3", "T4"])
    source = test.add_mutually_exclusive_group(required=True)
    source.add_argument("--reference", action="store_true")
    source.add_argument("--code", type=Path, help="가상 답안 Python 파일")
    source.add_argument("--split", choices=["dev", "validation"], help="분리가 고정된 답안 일괄 실행")
    export = commands.add_parser("export", help="분석용 CSV 내보내기")
    exports = export.add_subparsers(dest="action", required=True)
    tests = exports.add_parser("tests", help="개발용 C1·C2 결과")
    analysis = exports.add_parser("analysis", help="답안별 최종 판정과 검토 사유")
    analysis.add_argument("--split", choices=["dev", "validation"], default="dev")
    for action in (tests, analysis):
        action.add_argument("output", type=Path)
    for action in (table, analysis):
        action.add_argument("--model", action="append", choices=MODELS, help="분석 모델. 반복 지정 가능")
        action.add_argument("--runs", type=int, help="1회차부터 분석할 완료 회차 수")
        action.add_argument("--reference", type=Path, help="기준 점수 CSV 또는 JSONL")
    for action in (ingest, split, test, tests, analysis, batch, table):
        action.add_argument("--db", type=Path, default=DEFAULT_DB, help="연구용 SQLite 파일")
    args = parser.parse_args()
    if args.group == "test" and bool(args.task) == bool(args.split):
        parser.error("단건 실행은 --task와 함께, 일괄 실행은 --split만 지정하세요.")
    root = Path.cwd()
    try:
        if args.group == "image":
            print(json.dumps(build_image(), indent=2))
            return
        bundle = load_bundle(root)
        if args.group == "lock":
            if args.check:
                if args.thresholds or args.worker_version or args.change:
                    parser.error("--check는 단독으로 사용하세요.")
                report = active_lock(bundle, "validation")
                settings = report["settings"]
                WorkerClient(bundle).verify(settings["worker_version"], settings["thresholds"])
            else:
                if not args.thresholds or not args.worker_version:
                    parser.error("--thresholds와 --worker-version을 함께 지정하세요.")
                report = freeze(bundle, args.thresholds, args.worker_version, args.change)
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif args.group == "thresholds":
            report = threshold_table(args.db, bundle, models=args.model, runs=args.runs,
                                     reference=args.reference, gates=args.gate or DEFAULT_GATES,
                                     cutoffs=args.threshold or DEFAULT_CUTOFFS,
                                     target_accuracy=args.target_accuracy, target_coverage=args.target_coverage)
            if args.csv:
                write_table(report, args.csv)
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        elif args.group == "judge":
            report = run_judgments(args.db, bundle, args.runs, args.model, split=args.split,
                                   dry_run=args.dry_run,
                                   progress=lambda n, total: print(f"{n}/{total}건 완료", file=sys.stderr))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if report["stopped"]:
                parser.exit(1)
        elif args.group == "check":
            records = read_fixtures(root, bundle)
            if args.action == "import":
                report = prepare(root, bundle, records)
            else:
                if args.action == "run":
                    replay(root, bundle, records, jobs=args.jobs,
                           progress=lambda n, total: print(f"{n}/{total}건 실행", file=sys.stderr))
                report = summarize(root, bundle, records)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if report.get("verified") is False:
                parser.exit(1)
        elif args.group == "answers":
            if args.action == "import":
                report = import_answers(args.db, args.file, bundle, split_seed=args.split_seed)
            else:
                report = split_answers(args.db, args.seed, bundle, preview=args.preview)
            if report.get("split", report).get("coverage_met") is False:
                print("검증용 의도 단계별 15건 미충족. shortfalls에서 부족한 건수를 확인하세요.",
                      file=sys.stderr)
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif args.group == "export":
            if args.action == "analysis":
                report = export_analysis(args.db, args.output, bundle, split=args.split, models=args.model,
                                         runs=args.runs, reference=args.reference)
            else:
                report = export_tests(args.db, args.output, bundle)
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif args.group == "spec":
            document = worker_spec(bundle)
            target = root / "worker/src/spec.json"
            target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(target, document["spec_hash"])
        elif args.split:
            print(json.dumps(run_tests(args.db, bundle, args.split), ensure_ascii=False, indent=2))
        else:
            card = bundle["tasks"][args.task]
            code = card["reference"] if args.reference else args.code.read_text(encoding="utf-8-sig")
            checked = preprocess(args.task, code, "", tasks=bundle["tasks"])
            result = run_answer(code, card)
            report = {
                "task": args.task,
                "bundle_hash": bundle_hash(bundle),
                "image": IMAGE,
                "runtime": RUNTIME,
                "timing": timing_summary(c for g in result.values() for c in g["cases"]),
                "forbidden_calls": checked.forbidden_calls,
                **result,
            }
            print(json.dumps(report, ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        if args.group == "judge":
            parser.exit(130, "\n판정을 중단했습니다. 같은 명령으로 미완료 작업을 재개할 수 있습니다.\n")
        raise
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
