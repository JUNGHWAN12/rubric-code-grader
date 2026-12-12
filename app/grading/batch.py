"""Run C1/C2 only for the frozen development partition."""

import json
from pathlib import Path

from app.config import bundle_hash
from app.db import save_bundle, transaction
from app.grading.runner import run_answer


def run_dev_tests(db_path: Path, bundle: dict) -> dict:
    digest = bundle_hash(bundle)
    with transaction(db_path) as db:
        rows = db.execute("""
            SELECT a.answer_id, a.task, a.code, t.tested_at
            FROM answers a LEFT JOIN test_results t
              ON t.answer_id = a.answer_id AND t.bundle_hash = ?
            WHERE a.split = 'dev' ORDER BY a.answer_id
        """, (digest,)).fetchall()
        if not rows:
            raise ValueError("개발용 답안이 없습니다. 등록과 분리 결과를 확인하세요.")
        save_bundle(db, digest, bundle)

    executed = 0
    for row in rows:
        if row["tested_at"] is not None:
            continue
        # Docker runs outside the transaction. Commit one complete answer at a time.
        result = run_answer(row["code"], bundle["tasks"][row["task"]])
        with transaction(db_path) as db:
            db.execute("""
                INSERT INTO test_results(answer_id, bundle_hash, result) VALUES (?, ?, ?)
                ON CONFLICT(answer_id, bundle_hash) DO NOTHING
            """, (row["answer_id"], digest, json.dumps(result, ensure_ascii=False)))
        executed += 1
    return {"split": "dev", "bundle_hash": digest, "executed": executed, "reused": len(rows) - executed}
