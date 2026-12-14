"""Export complete local C1/C2 results for notebook analysis."""

import csv
import json
from pathlib import Path

from app.config import bundle_hash
from app.db import transaction
from app.grading.runtime import RUNTIME


def export_tests(db_path: Path, output: Path, bundle: dict) -> dict:
    digest = bundle_hash(bundle)
    with transaction(db_path) as db:
        rows = db.execute("""
            SELECT a.answer_id, a.task, a.split, a.code, a.explanation, t.tested_at, t.result
            FROM answers a LEFT JOIN test_results t
              ON t.answer_id = a.answer_id AND t.bundle_hash = ? AND t.runtime = ?
            WHERE a.split = 'dev' ORDER BY a.answer_id
        """, (digest, RUNTIME)).fetchall()
    if not rows or any(row["result"] is None for row in rows):
        raise ValueError("현재 설정의 개발용 테스트가 끝나지 않았습니다. test run --split dev를 실행하세요.")

    count = 0
    with output.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["answer_id", "task", "split", "code", "explanation", "bundle_hash",
                         "tested_at", "group", "case_number", "input", "expected", "output",
                         "passed", "elapsed_ms", "error", "stderr_last_line", "runtime"])
        for row in rows:
            result = json.loads(row["result"])
            for group in ("C1", "C2"):
                for number, case in enumerate(result[group]["cases"], 1):
                    writer.writerow([row["answer_id"], row["task"], row["split"], row["code"],
                                     row["explanation"], digest, row["tested_at"], group, number,
                                     case["input"], case["expected"], case["output"], case["passed"],
                                     case["elapsed_ms"], case["error"], case.get("stderr_last_line"), RUNTIME])
                    count += 1
    return {"split": "dev", "answers": len(rows), "rows": count, "bundle_hash": digest}
