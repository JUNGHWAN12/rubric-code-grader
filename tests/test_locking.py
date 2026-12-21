from copy import deepcopy
import csv
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app.answers import import_answers
from app.config import load_bundle, worker_spec
from app.db import transaction
from app.grading.batch import run_tests
from app.judges.batch import run_judgments
from app.judges.client import Judgment, MODELS, WorkerClient, WorkerError
from app.research.analysis import export_analysis
from app.research.locking import active_lock, freeze

ROOT = Path(__file__).resolve().parents[1]
VERSION = "c" * 40


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lock = self.root / "locks/v1.1.json"
        self.enterContext(patch("app.research.locking.LOCK_PATH", self.lock))
        self.db = self.root / "grade.db"
        self.bundle = load_bundle(ROOT)
        self.spec = worker_spec(self.bundle)["spec_hash"]
        import_answers(self.db, ROOT / "examples/answers.jsonl", self.bundle, split_seed=20261212)
        self.path = self.root / "thresholds.json"
        self.limits = dict(G=0.8, Q1=0.75, Q2=0.6, Q3=0.7, Q4=0.85)
        self.path.write_text(json.dumps({MODELS[0]: self.limits}))
        clock = self.enterContext(patch("app.judges.batch.time"))
        clock.monotonic.return_value = 1

    def test_requires_lock_for_all_validation_paths(self):
        with patch("app.judges.batch.WorkerClient") as worker, patch("app.grading.batch.run_answer") as run:
            with self.assertRaisesRegex(ValueError, "잠금"):
                run_judgments(self.db, self.bundle, 1, split="validation")
            with self.assertRaisesRegex(ValueError, "잠금"):
                run_tests(self.db, self.bundle, "validation")
            with self.assertRaisesRegex(ValueError, "잠금"):
                export_analysis(self.db, self.root / "out.csv", self.bundle, split="validation")
            run.assert_not_called()
            worker.assert_not_called()
        self.assertFalse((self.root / "out.csv").exists())

    def test_invalid_settings_and_duplicates(self):
        with self.assertRaises(ValueError):
            freeze(self.bundle, self.path, "short")
        for bad in ({}, {"other": self.limits}, {MODELS[0]: {"G": 0.3}},
                    {MODELS[0]: dict(self.limits, G=True)}, {MODELS[0]: dict(self.limits, Q4=1.01)},
                    {MODELS[0]: dict(self.limits, G=float("nan"))}):
            self.path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                freeze(self.bundle, self.path, VERSION)
        self.path.write_text('{"G":0.4,"G":0.3}')
        with self.assertRaisesRegex(ValueError, "중복"):
            freeze(self.bundle, self.path, VERSION)
        self.assertFalse(self.lock.exists())

    def test_history_and_tampering(self):
        first = freeze(self.bundle, self.path, VERSION)
        self.assertEqual(first, freeze(self.bundle, self.path, VERSION))
        self.assertEqual(first, active_lock(self.bundle, "validation"))
        self.path.write_text(json.dumps({MODELS[0]: dict(self.limits, Q2=0.5)}))
        with self.assertRaisesRegex(ValueError, "변경 사유"):
            freeze(self.bundle, self.path, VERSION)
        second = freeze(self.bundle, self.path, VERSION, "Q2 조정")
        self.assertEqual(second["previous"], first["id"])
        self.assertTrue(second["at"])
        doc = json.loads(self.lock.read_text())
        self.assertEqual(doc["history"], [first, second])
        doc["history"][0]["settings"]["thresholds"][MODELS[0]]["Q3"] = 0
        self.lock.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "이력"):
            active_lock(self.bundle, "dev")

    def test_mismatched_bundle_models_and_preflight(self):
        freeze(self.bundle, self.path, VERSION)
        changed = deepcopy(self.bundle)
        changed["rubric"]["version"] = "other"
        with patch("app.judges.batch.WorkerClient") as worker:
            for split in ("dev", "validation"):
                with self.assertRaises(ValueError):
                    run_judgments(self.db, changed, 1, split=split)
                with self.assertRaises(ValueError):
                    run_judgments(self.db, self.bundle, 1, MODELS[1:2], split=split)
            run_judgments(self.db, self.bundle, 1, split="validation", dry_run=True)
            worker.assert_not_called()
            worker.return_value.verify.side_effect = WorkerError("lock_mismatch")
            with self.assertRaises(WorkerError):
                run_judgments(self.db, self.bundle, 1, split="validation")
            worker.return_value.judge.assert_not_called()

    def test_version_and_returned_model_checked_on_each_response(self):
        with patch.dict("os.environ", GRADER_WORKER_URL="https://example.test", GRADER_BATCH_TOKEN="test"):
            client = WorkerClient(self.bundle)
        with patch.object(client, "_post") as post:
            post.return_value = (200, {"worker_version": VERSION, "models": []})
            with self.assertRaisesRegex(WorkerError, "lock_mismatch"):
                client.verify(VERSION, MODELS[:1])
            post.return_value = (200, {"worker_version": VERSION, "models": list(MODELS)})
            client.verify(VERSION, MODELS[:1])
            for data, error in [({"worker_version": "d"*40}, "lock_mismatch"),
                                ({"worker_version": VERSION, "model_returned": "other"}, "model_mismatch")]:
                post.return_value = (200, data)
                with self.assertRaisesRegex(WorkerError, error):
                    client.judge("G", MODELS[0], "T1", "pass", "")
                self.assertEqual(post.call_args.args[0]["worker_version"], VERSION)

    def test_interrupted_gate_resume_and_separate_revision(self):
        first = freeze(self.bundle, self.path, VERSION)
        def refuse(item, model, *_):
            self.assertEqual(item, "G")
            return Judgment(dict(worker_version=VERSION, spec_hash=self.spec, model_requested=model),
                            None, None, "refusal")

        def stop(n, total):
            raise KeyboardInterrupt

        with patch("app.judges.batch.WorkerClient") as worker:
            worker.return_value.judge.side_effect = refuse
            with self.assertRaises(KeyboardInterrupt):
                run_judgments(self.db, self.bundle, 1, split="validation", progress=stop)
            result = run_judgments(self.db, self.bundle, 1, split="validation")
            self.assertEqual((result["reused"], result["finished"], result["skipped"]), (1, 9, 40))
            self.assertEqual(worker.return_value.judge.call_count, 10)
            out = self.root / "review.csv"
            export_analysis(self.db, out, self.bundle, split="validation")
            with out.open(encoding="utf-8-sig") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 50)
            self.assertEqual({r["review_reason"] for r in rows}, {"gate_refusal"})
            self.assertEqual({r["lock_id"] for r in rows}, {first["id"]})
            self.path.write_text(json.dumps({MODELS[0]: dict(self.limits, G=0.5)}))
            freeze(self.bundle, self.path, VERSION, "관문 변경")
            with self.assertRaises(ValueError):
                export_analysis(self.db, self.root / "stale.csv", self.bundle, split="validation")
            self.assertEqual(run_judgments(self.db, self.bundle, 1, split="validation")["finished"], 10)
        with transaction(self.db) as db:
            self.assertEqual(db.execute("SELECT count(DISTINCT lock_id) FROM judgments").fetchone()[0], 2)

    def test_legacy_judgment_migration_keeps_unique_results(self):
        with transaction(self.db) as db:
            db.execute("DROP INDEX judge_final_by_lock")
            db.execute("ALTER TABLE judge_attempts DROP COLUMN lock_id")
            db.execute("""CREATE UNIQUE INDEX judge_final_key ON judge_attempts
                (answer_id,item,model,bundle_hash,run) WHERE state='final'""")
            statement = """INSERT INTO judge_attempts(answer_id,item,model,bundle_hash,run,state)
                SELECT answer_id,'G',?,bundle_hash,1,'final' FROM answers WHERE split='dev'"""
            db.execute(statement, MODELS[:1])
        with transaction(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM judgments WHERE lock_id=''").fetchone()[0], 4)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(statement, MODELS[:1])
