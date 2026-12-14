"""Image preparation, sandbox provenance and timing summaries without a Docker daemon."""

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app.answers import import_answers
from app.config import load_bundle
from app.db import transaction
from app.grading import runtime
from app.grading.batch import run_dev_tests
from app.grading.timing import timing_summary
from app.research.export import export_tests


ROOT = Path(__file__).resolve().parents[1]


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_only_valid_builds_replace_the_existing_pin(self):
        pin = self.root / "local.iid"
        pin.write_text("sha256:" + "1" * 64)
        self.enterContext(patch.object(runtime, "PIN", pin))
        with patch.object(runtime.subprocess, "run") as build:
            build.return_value.returncode = 1
            with self.assertRaises(RuntimeError):
                runtime.build_image()
            self.assertEqual(runtime._read_pin(pin), "sha256:" + "1" * 64)
            def write_id(command):
                self.assertIn("--network=none", command)
                self.assertEqual(command[-1], str(runtime.CONTEXT))
                Path(command[command.index("--iidfile") + 1]).write_text(output)
                return build.return_value
            build.side_effect = write_id
            build.return_value.returncode = 0
            output = "python:latest"
            with self.assertRaises(ValueError):
                runtime.build_image()
            self.assertEqual(runtime._read_pin(pin), "sha256:" + "1" * 64)
            output = "sha256:" + "2" * 64
            self.assertEqual(runtime.build_image()["image"], output)
            self.assertEqual(runtime._read_pin(pin), output)

    def test_timing_boundaries_and_missing_groups(self):
        self.assertIsNone(timing_summary([])["runtime_error_within_2x"])
        cases = [{"elapsed_ms": ms, "error": None} for ms in (299, 301)]
        self.assertIsNone(timing_summary(cases)["runtime_error_median_ms"])
        cases += [{"elapsed_ms": 600, "error": "runtime_error"},
                  {"elapsed_ms": 601, "error": "timeout"}]
        result = timing_summary(cases)
        self.assertEqual(result["normal_median_ms"], 300)
        self.assertEqual(result["slow_cases"], 1)
        self.assertTrue(result["runtime_error_within_2x"])
        cases.append({"elapsed_ms": 601, "error": "runtime_error"})
        self.assertFalse(timing_summary(cases)["runtime_error_within_2x"])

    def test_migration_preserves_unversioned_results(self):
        path = self.root / "old.db"
        bundle = load_bundle(ROOT)
        import_answers(path, ROOT / "examples/answers.jsonl", bundle)
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.executescript("""
            DROP TABLE test_results;
            CREATE TABLE test_results (
                answer_id TEXT, bundle_hash TEXT, result TEXT, tested_at TEXT,
                PRIMARY KEY (answer_id, bundle_hash));
            INSERT INTO test_results SELECT answer_id, bundle_hash, '{}', 'old' FROM answers;
        """)
        with transaction(path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM test_results WHERE "
                                        "runtime='legacy' AND result='{}' AND tested_at='old'").fetchone()[0], 14)
        with transaction(path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM test_results").fetchone()[0], 14)

    @patch("app.grading.batch.run_answer")
    def test_runtime_partitions_dev_cache_and_export(self, run):
        db_path = self.root / "test.sqlite3"
        bundle = load_bundle(ROOT)
        import_answers(db_path, ROOT / "examples/answers.jsonl", bundle, split_seed=20261212)
        run.return_value = {"C1": {"cases": [{"elapsed_ms": 610, "error": "runtime_error"}]}}
        report = run_dev_tests(db_path, bundle)
        self.assertEqual(report["timing"]["slow_cases"], 4)
        self.assertEqual(run_dev_tests(db_path, bundle)["timing"], report["timing"])
        self.assertEqual(run.call_count, 4)
        with patch("app.research.export.RUNTIME", "next"), self.assertRaises(ValueError):
            export_tests(db_path, self.root / "stale.csv", bundle)
        with patch("app.grading.batch.RUNTIME", "next"):
            self.assertEqual(run_dev_tests(db_path, bundle)["executed"], 4)
        with transaction(db_path) as db:
            saved = db.execute("SELECT runtime, result FROM test_results").fetchall()
            self.assertEqual(len(saved), 8)
            self.assertEqual({row["runtime"] for row in saved}, {runtime.RUNTIME, "next"})
            self.assertTrue(all(json.loads(row["result"]) == run.return_value for row in saved))
