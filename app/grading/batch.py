"""Run C1/C2 on the selected partition after checking validation settings."""

import json
from pathlib import Path

from app.config import bundle_hash
from app.db import save_bundle, transaction
from app.grading.runner import run_answer
from app.grading.runtime import IMAGE, RUNTIME
from app.grading.timing import timing_summary
from app.research.locking import active_lock


def run_dev_tests(db_path: Path, bundle: dict) -> dict:
    return run_tests(db_path, bundle, "dev")


def run_tests(db_path: Path, bundle: dict, split: str) -> dict:
    active_lock(bundle, split)
    digest = bundle_hash(bundle)
    with transaction(db_path) as db:
        rows = db.execute("""
            SELECT a.answer_id, a.task, a.code, t.result
            FROM answers a LEFT JOIN test_results t
              ON t.answer_id = a.answer_id AND t.bundle_hash = ? AND t.runtime = ?
            WHERE a.split = ? AND EXISTS (SELECT 1 FROM answer_split) ORDER BY a.answer_id
        """, (digest, RUNTIME, split)).fetchall()
        if not rows:
            raise ValueError("답안이 없습니다. 등록과 분리 결과를 확인하세요.")
        save_bundle(db, digest, bundle)

    executed = 0
    cases = []
    for row in rows:
        if row["result"] is not None:
            result = json.loads(row["result"])
        else:
            # Docker runs outside the transaction. Commit one complete answer at a time.
            result = run_answer(row["code"], bundle["tasks"][row["task"]])
            with transaction(db_path) as db:
                db.execute("""
                    INSERT INTO test_results(answer_id, bundle_hash, runtime, result) VALUES (?, ?, ?, ?)
                    ON CONFLICT(answer_id, bundle_hash, runtime) DO NOTHING
                """, (row["answer_id"], digest, RUNTIME, json.dumps(result, ensure_ascii=False)))
            executed += 1
        for group in result.values():
            cases.extend(group["cases"])
    return {"split": split, "bundle_hash": digest, "executed": executed, "reused": len(rows) - executed,
            "runtime": RUNTIME, "image": IMAGE, "timing": timing_summary(cases)}
