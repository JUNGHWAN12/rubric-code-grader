"""Resumable development judgments. Never hold the research DB open over HTTP."""

from contextlib import closing, contextmanager
import json
import sqlite3
import time

from app.config import bundle_hash
from app.db import save_bundle, transaction
from app.grading.preprocess import preprocess
from app.judges.client import MODELS, WorkerClient, WorkerError

ITEMS = ("G", "Q1", "Q2", "Q3", "Q4")
MAX_RETRIES = 5


@contextmanager
def _exclusive_run(path):
    # A separate SQLite writer lock works on Windows too and expires on process exit.
    # Docker results can still be written to the actual database during an outage.
    with closing(sqlite3.connect(str(path.resolve()) + ".judge.sqlite3", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise RuntimeError("같은 DB의 일괄 판정이 이미 실행 중입니다.") from None
        yield


def _prepare(path, bundle, digest, dry_run):
    with transaction(path) as db:
        rows = db.execute("""
            SELECT answer_id, task, code, explanation FROM answers
            WHERE split='dev' AND EXISTS (SELECT 1 FROM answer_split)
            ORDER BY answer_id
        """).fetchall()
        if not rows:
            raise ValueError("개발용 답안이 없습니다. 답안 등록과 분리 고정을 확인하세요.")
        answers, reviews = [], {}
        for row in rows:
            # Reapply the current task settings even when the imported bundle is older.
            checked = preprocess(row["task"], row["code"], row["explanation"], tasks=bundle["tasks"])
            if checked.privacy_flags:
                raise ValueError("설명문에 개인정보 의심 패턴이 있습니다. 판정을 중단합니다.")
            if checked.cleaned_code is None:
                reviews[row["answer_id"]] = "syntax_error"
            elif len(checked.cleaned_code.encode()) + len(row["explanation"].encode()) > 16384:
                reviews[row["answer_id"]] = "too_large"
            else:
                answers.append((row["answer_id"], row["task"], checked.cleaned_code, row["explanation"]))
        if not dry_run:
            save_bundle(db, digest, bundle)
            db.executemany("INSERT OR IGNORE INTO judge_reviews VALUES (?, ?, ?)",
                           [(key, digest, reason) for key, reason in reviews.items()])
            db.execute("UPDATE judge_attempts SET state='interrupted' WHERE state='started'")
        completed = {
            (r["answer_id"], r["item"], r["model"], r["run"]): (r["model_changed"], r["review"])
            for r in db.execute("""
                SELECT j.answer_id, item, model, run, model_changed, review
                FROM judgments j JOIN answers a ON a.answer_id=j.answer_id
                WHERE j.bundle_hash=? AND a.split='dev'
            """, (digest,))
        }
    return answers, reviews, completed


def _start(path, key, digest):
    with transaction(path) as db:
        return db.execute("""
            INSERT INTO judge_attempts(answer_id, item, model, run, bundle_hash)
            VALUES (?, ?, ?, ?, ?)
        """, (*key, digest)).lastrowid


def _finish(path, attempt, *, result=None, error=None):
    if error is not None:
        status, response = error.status, error.response
    else:
        status, response = (422 if result.review == "refusal" else 200), result.response
    with transaction(path) as db:
        db.execute("""
            UPDATE judge_attempts SET state=?, finished_at=CURRENT_TIMESTAMP, http_status=?,
                error=?, response=?, level=?, confidence=?, review=?, model_changed=? WHERE id=?
        """, ("failed" if error else "final", status, str(error) if error else None,
              json.dumps(response, ensure_ascii=False, allow_nan=False) if response else None,
              result.level if result else None, result.confidence if result else None,
              result.review if result else None, int(result.model_changed) if result else 0, attempt))


def run_judgments(path, bundle, runs, models=MODELS, *, dry_run=False, progress=None):
    if type(runs) is not int or runs < 1:
        raise ValueError("--runs는 1 이상의 정수여야 합니다.")
    if not models or len(set(models)) != len(models) or not set(models) <= set(MODELS):
        raise ValueError("허용된 모델을 중복 없이 선택하세요.")
    if not path.is_file():
        raise ValueError("먼저 답안을 등록하고 분리를 고정하세요.")
    digest = bundle_hash(bundle)
    with _exclusive_run(path):
        answers, reviews, completed = _prepare(path, bundle, digest, dry_run)
        total = len(answers) * len(ITEMS) * len(models) * runs
        report = {"split": "dev", "bundle_hash": digest, "runs": runs, "models": list(models),
                  "answers": len(answers) + len(reviews), "answer_reviews": reviews,
                  "planned": total, "reused": 0, "finished": 0, "pending": total,
                  "attempts": 0, "model_changes": 0, "item_reviews": 0,
                  "dry_run": dry_run, "stopped": None}
        ids = {a[0] for a in answers}
        for (answer_id, item, model, run), (changed, review) in completed.items():
            if answer_id in ids and item in ITEMS and model in models and run <= runs:
                report["model_changes"] += changed
                report["item_reviews"] += review is not None
                report["reused"] += 1
        report["pending"] -= report["reused"]
        if dry_run or not report["pending"]:
            return report

        client = WorkerClient(bundle)
        next_call = 0
        jobs = (((answer_id, item, model, run), task, code, explanation)
                for run in range(1, runs + 1) for model in models
                for answer_id, task, code, explanation in answers for item in ITEMS)
        for key, task, code, explanation in jobs:
            if key in completed:
                continue
            _, item, model, _ = key
            for retry in range(MAX_RETRIES + 1):
                delay = next_call - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                attempt = _start(path, key, digest)
                report["attempts"] += 1
                next_call = time.monotonic() + 2  # 30 starts per minute across all models
                try:
                    result = client.judge(item, model, task, code, explanation)
                except WorkerError as exc:
                    _finish(path, attempt, error=exc)
                    if (exc.status in (429, 502) and retry < MAX_RETRIES
                            and str(exc) not in ("spec_mismatch", "unsafe_response")):
                        next_call = time.monotonic() + 2 ** (retry + 1)
                        continue
                    report["stopped"] = {"reason": str(exc), "http_status": exc.status}
                    return report
                _finish(path, attempt, result=result)
                report["finished"] += 1
                report["pending"] -= 1
                report["model_changes"] += result.model_changed
                report["item_reviews"] += result.review is not None
                if progress:
                    progress(total - report["pending"], total)
                break
        return report
