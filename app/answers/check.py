"""Local, isolated replay of the four published AI-generated check fixtures."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import tokenize

from app.answers.ingest import ITEMS, ingest_file, normalize_answer, read_records
from app.config import bundle_hash
from app.db import transaction
from app.grading.runner import run_answer
from app.grading.runtime import IMAGE, RUNTIME
from app.grading.timing import timing_summary

CHECK_DB = Path("data/check.sqlite3")
CONVERTED = Path("data/check-answers.jsonl")
FIXTURES = Path("examples/check-answers")
REQUIRED = {"id", "task", "scope", "code", "explanation", "error", "comment", "forbidden",
            "C1", "C2", "C1_detail", "C2_detail", *ITEMS}


def read_fixtures(root, bundle):
    source = root / FIXTURES
    tests = json.loads((source / "tests.json").read_text(encoding="utf-8"))
    records = {}
    for task, card in bundle["tasks"].items():
        groups = card["tests"]
        for group, label in (("C1", "기본"), ("C2", "경계")):
            pairs = [[case["input"], case["expected"]] for case in groups[group]]
            if not isinstance(tests, dict) or not isinstance(tests.get(task), dict) or tests[task].get(label) != pairs:
                raise ValueError(f"{task} {group} 테스트가 점검용 원본과 다릅니다.")
        start = len(records)
        for line, row in read_records(source / f"{task}.jsonl"):
            if not isinstance(row, dict) or not REQUIRED <= row.keys():
                raise ValueError(f"{task} {line}행의 필수 항목을 확인하세요.")
            if (row["task"] != task or not isinstance(row["id"], str) or row["id"] in records or
                    row["scope"] not in ("범위 안", "범위 밖")):
                raise ValueError(f"{task} {line}행의 과제·번호·범위를 확인하세요.")
            for group in ("C1", "C2"):
                detail = row[f"{group}_detail"]
                if (not isinstance(detail, str) or len(detail) != len(groups[group]) or
                        set(detail) - {"O", "X"} or row[group] != f"{detail.count('O')}/{len(detail)}"):
                    raise ValueError(f"{task} {line}행의 {group} 기대값이 올바르지 않습니다.")
            records[row["id"]] = row
        if len(records) - start != 300:
            raise ValueError(f"{task} 점검용 답안은 300건이어야 합니다.")
    return records


def convert(row):
    outside = row["scope"] == "범위 밖"
    return {
        "answer_id": row["id"], "task": row["task"], "author_code": "AI",
        "intended_level": "점검용", "error_type": "" if row["error"] == "none" else row["error"],
        "out_of_scope": outside, "code": row["code"], "explanation": row["explanation"],
        **{item: row[item] for item in ITEMS if not (outside and row[item] == "-")},
    }


def prepare(root, bundle, records):
    """Keep the converted file out of Git. Never overwrite a different input file."""
    path = root / CONVERTED
    path.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(json.dumps(convert(row), ensure_ascii=False) + "\n" for row in records.values())
    if path.exists():
        if path.read_text(encoding="utf-8") != data:
            raise ValueError(f"{path}에 다른 내용이 있습니다. 점검용 파일을 확인하세요.")
    else:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(data)
    with transaction(root / CHECK_DB, check_only=True) as db:
        result = ingest_file(db, path, bundle)
        if result["total"] != len(records):
            raise ValueError("점검용 DB의 답안 수가 원본과 다릅니다.")
        return result


def _registered(root, bundle, records):
    digest = bundle_hash(bundle)
    if not (root / CHECK_DB).is_file():
        raise ValueError("check import로 점검용 답안을 먼저 등록하세요.")
    with transaction(root / CHECK_DB, check_only=True) as db:
        rows = db.execute("""
            SELECT a.answer_id, a.task, a.code, a.cleaned_code, a.forbidden_calls, a.split,
                   a.bundle_hash, a.source_hash, t.result
            FROM answers a LEFT JOIN test_results t
              ON a.answer_id=t.answer_id AND t.bundle_hash=? AND t.runtime=?
            ORDER BY a.answer_id
        """, (digest, RUNTIME)).fetchall()
    if not rows or len(rows) != len(records):
        raise ValueError("check import로 점검용 답안을 먼저 등록하세요.")
    for row in rows:
        original = records.get(row["answer_id"])
        if (not original or row["task"] != original["task"] or row["code"] != original["code"]
                or row["source_hash"] != bundle_hash(normalize_answer(convert(original), bundle))
                or row["bundle_hash"] != digest or row["split"] is not None):
            raise ValueError("점검용 원본 또는 설정이 등록 당시와 다릅니다.")
    return rows


def replay(root, bundle, records, jobs=1, progress=None):
    """Use a fresh sandbox for each answer. Only the main thread writes SQLite."""
    path = root / CHECK_DB
    digest = bundle_hash(bundle)
    pending = [r for r in _registered(root, bundle, records) if r["result"] is None]

    def execute(row):
        result = run_answer(row["code"], bundle["tasks"][row["task"]])
        return row["answer_id"], json.dumps(result, ensure_ascii=False)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for start in range(0, len(pending), jobs * 2):
            for i, result in enumerate(pool.map(execute, pending[start:start + jobs * 2]), start + 1):
                with transaction(path, check_only=True) as db:
                    db.execute("""
                        INSERT INTO test_results(answer_id, bundle_hash, runtime, result) VALUES (?, ?, ?, ?)
                        ON CONFLICT(answer_id, bundle_hash, runtime) DO NOTHING
                    """, (result[0], digest, RUNTIME, result[1]))
                if progress and (i % 50 == 0 or i == len(pending)):
                    progress(i, len(pending))
    return len(pending)


def summarize(root, bundle, records):
    """Compare O/X per input, including deliberately failing answers. Never export source."""
    rows = _registered(root, bundle, records)
    stats = {task: {g: {"cases": 0, "passed": 0, "matched": 0} for g in ("C1", "C2")}
             for task in bundle["tasks"]}
    errors = Counter()
    timed = []
    mismatches = []
    issues = []
    pending = forbidden = removed = 0
    for row in rows:
        key = row["answer_id"]
        record = records[key]
        calls = {name + "()" for name, _ in json.loads(row["forbidden_calls"])}
        forbidden += bool(calls)
        if ", ".join(sorted(calls)) != record["forbidden"]:
            issues.append({"id": key, "issue": "forbidden_calls"})
        cleaned = row["cleaned_code"]
        if cleaned is None or any(t.type == tokenize.COMMENT for t in
                                  tokenize.generate_tokens(io.StringIO(cleaned).readline)):
            issues.append({"id": key, "issue": "preprocessing"})
        elif record["comment"] == "bad":
            removed += 1
        if row["result"] is None:
            pending += 1
            continue
        result = json.loads(row["result"])
        for group in ("C1", "C2"):
            counts = stats[row["task"]][group]
            expected = record[group + "_detail"]
            cases = result[group]["cases"]
            timed.extend(cases)
            for i, (case, mark) in enumerate(zip(cases, expected, strict=True), 1):
                actual = "O" if case["passed"] else "X"
                counts["cases"] += 1
                counts["passed"] += case["passed"]
                counts["matched"] += actual == mark
                if case.get("error"):
                    errors[case["error"]] += 1
                if actual != mark:
                    mismatches.append({"id": key, "group": group, "case": i, "expected": mark,
                                       "actual": actual, "error": case.get("error")})
    total = sum(g["cases"] for task in stats.values() for g in task.values())
    return {
        "verified": not (pending or mismatches or issues),
        "answers": len(rows), "pending": pending, "cases": total, "matched": total - len(mismatches),
        "tasks": stats, "errors": dict(errors), "mismatches": mismatches,
        "runtime": RUNTIME, "image": IMAGE, "timing": timing_summary(timed),
        "preprocessing_issues": issues, "forbidden_answers": forbidden,
        "inducing_comments_removed": removed, "bundle_hash": bundle_hash(bundle),
    }
