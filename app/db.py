"""Local storage for synthetic research answers."""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

DEFAULT_DB = Path("data/grader.sqlite3")

_TEST_RESULTS = """
CREATE TABLE IF NOT EXISTS test_results (
    answer_id TEXT NOT NULL REFERENCES answers(answer_id),
    bundle_hash TEXT NOT NULL REFERENCES bundles(hash),
    runtime TEXT NOT NULL,
    result TEXT NOT NULL,
    tested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (answer_id, bundle_hash, runtime)
)
"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dataset (
    id INTEGER PRIMARY KEY CHECK (id=1),
    kind TEXT NOT NULL CHECK (kind IN ('research','check'))
);
CREATE TABLE IF NOT EXISTS bundles (
    hash TEXT PRIMARY KEY NOT NULL,
    config TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS answers (
    answer_id TEXT PRIMARY KEY NOT NULL,
    task TEXT NOT NULL,
    author_code TEXT NOT NULL,
    intended_level TEXT NOT NULL,
    error_type TEXT NOT NULL,
    out_of_scope INTEGER NOT NULL CHECK (out_of_scope IN (0, 1)),
    code TEXT NOT NULL,
    explanation TEXT NOT NULL,
    intended_scores TEXT NOT NULL,
    cleaned_code TEXT,
    syntax_error_line INTEGER,
    forbidden_calls TEXT NOT NULL,
    registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    bundle_hash TEXT NOT NULL REFERENCES bundles(hash),
    source_hash TEXT NOT NULL,
    split TEXT CHECK (split IN ('dev', 'validation'))
);
CREATE TABLE IF NOT EXISTS answer_split (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    seed TEXT NOT NULL,
    summary TEXT NOT NULL,
    frozen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS judge_reviews (
    answer_id TEXT NOT NULL REFERENCES answers(answer_id),
    bundle_hash TEXT NOT NULL REFERENCES bundles(hash),
    reason TEXT NOT NULL,
    PRIMARY KEY (answer_id, bundle_hash)
);
CREATE TABLE IF NOT EXISTS judge_attempts (
    id INTEGER PRIMARY KEY,
    answer_id TEXT NOT NULL REFERENCES answers(answer_id),
    item TEXT NOT NULL,
    model TEXT NOT NULL,
    bundle_hash TEXT NOT NULL REFERENCES bundles(hash),
    lock_id TEXT NOT NULL DEFAULT '',
    run INTEGER NOT NULL CHECK (run > 0),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    state TEXT NOT NULL DEFAULT 'started'
        CHECK (state IN ('started', 'interrupted', 'failed', 'final')),
    http_status INTEGER,
    error TEXT,
    response TEXT,
    level TEXT,
    confidence REAL,
    review TEXT,
    model_changed INTEGER NOT NULL DEFAULT 0
);
CREATE VIEW IF NOT EXISTS judgments AS SELECT * FROM judge_attempts WHERE state='final';
"""


def save_bundle(db, digest, bundle):
    db.execute("INSERT OR IGNORE INTO bundles(hash, config) VALUES (?, ?)",
               (digest, json.dumps(bundle, ensure_ascii=False)))


@contextmanager
def transaction(path: Path, *, check_only=False):
    """Serialize imports and split decisions so a frozen dataset cannot grow."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(_SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            kind = "check" if check_only else "research"
            dataset = db.execute("SELECT kind FROM dataset WHERE id=1").fetchone()
            if dataset is None:
                # A pre-existing unmarked dataset is research data.
                existing = db.execute("SELECT 1 FROM answers LIMIT 1").fetchone()
                if check_only and existing:
                    raise ValueError("기존 연구용 답안이 있는 DB는 점검용으로 쓸 수 없습니다.")
                db.execute("INSERT INTO dataset VALUES (1, ?)", (kind,))
            elif dataset["kind"] != kind:
                raise ValueError("점검용 DB와 연구용 DB는 섞을 수 없습니다.")
            if "lock_id" not in {row["name"] for row in db.execute("PRAGMA table_info(judge_attempts)")}:
                db.execute("ALTER TABLE judge_attempts ADD COLUMN lock_id TEXT NOT NULL DEFAULT ''")
                db.execute("DROP INDEX IF EXISTS judge_final_key")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS judge_final_by_lock
                          ON judge_attempts(answer_id,item,model,bundle_hash,run,lock_id) WHERE state='final'""")
            # Keep historical results but never reuse unversioned timings for a new runner.
            columns = {r["name"] for r in db.execute("PRAGMA table_info(test_results)")}
            if columns and "runtime" not in columns:
                db.execute("ALTER TABLE test_results RENAME TO test_results_v1")
                db.execute(_TEST_RESULTS)
                db.execute("""
                    INSERT INTO test_results(answer_id, bundle_hash, runtime, result, tested_at)
                    SELECT answer_id, bundle_hash, 'legacy', result, tested_at FROM test_results_v1
                """)
                db.execute("DROP TABLE test_results_v1")
            elif not columns:
                db.execute(_TEST_RESULTS)
            yield db
    finally:
        db.close()
