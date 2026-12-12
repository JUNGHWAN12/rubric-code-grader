"""Local storage for synthetic research answers."""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

DEFAULT_DB = Path("data/grader.sqlite3")

_SCHEMA = """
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
CREATE TABLE IF NOT EXISTS test_results (
    answer_id TEXT NOT NULL REFERENCES answers(answer_id),
    bundle_hash TEXT NOT NULL REFERENCES bundles(hash),
    result TEXT NOT NULL,
    tested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (answer_id, bundle_hash)
);
"""


def save_bundle(db, digest, bundle):
    db.execute("INSERT OR IGNORE INTO bundles(hash, config) VALUES (?, ?)",
               (digest, json.dumps(bundle, ensure_ascii=False)))


@contextmanager
def transaction(path: Path):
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
            yield db
    finally:
        db.close()
