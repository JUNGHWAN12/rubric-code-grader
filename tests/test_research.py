import csv
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.answers import import_answers, split_answers
from app.config import bundle_hash, load_bundle
from app.db import transaction
from app.grading.batch import run_dev_tests
from app.research.export import export_tests


class ResearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.db = root / "grade.db"
        self.csv = root / "tests.csv"
        self.bundle = load_bundle(Path(__file__).resolve().parents[1])
        source = root / "answers.csv"
        with source.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["answer_id", "task", "author_code", "intended_level", "error_type",
                             "out_of_scope", "code", "explanation"])
            for i in range(10):
                writer.writerow([str(i), "T1", "R", "중", "", 0, f'x = {i}\nprint("가, 나")\n', "한글\n설명"])
        import_answers(self.db, source, self.bundle)

    @staticmethod
    def run_fake(code, task):
        return {group: {"passed": 1, "total": 1, "cases": [
            {"input": "1 2", "expected": "가, 나", "output": "가, 나\n",
             "passed": True, "error": None, "elapsed_ms": 7},
        ]} for group in ("C1", "C2")}

    @patch("app.grading.batch.run_answer")
    def test_only_dev_runs_and_exports_and_versions_are_distinct(self, run):
        run.side_effect = self.run_fake
        with self.assertRaises(ValueError):
            run_dev_tests(self.db, self.bundle)
        run.assert_not_called()
        split_answers(self.db, 17, self.bundle)
        with transaction(self.db) as db:
            expected = dict(db.execute("SELECT answer_id, code FROM answers WHERE split = 'dev' ORDER BY answer_id"))
        self.assertEqual(len(expected), 3)
        run_dev_tests(self.db, self.bundle)
        self.assertEqual([call.args[0] for call in run.call_args_list], list(expected.values()))
        export_tests(self.db, self.csv, self.bundle)
        with self.csv.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 6)
        self.assertEqual({row["answer_id"] for row in rows}, set(expected))
        for row in rows:
            self.assertEqual(row["code"], expected[row["answer_id"]])
            self.assertEqual(row["explanation"], "한글\n설명")
            self.assertEqual(row["output"], "가, 나\n")
            self.assertEqual(row["bundle_hash"], bundle_hash(self.bundle))
        with self.assertRaises(FileExistsError):
            export_tests(self.db, self.csv, self.bundle)
        changed = deepcopy(self.bundle)
        changed["rubric"]["version"] = "next"
        with self.assertRaises(ValueError):
            export_tests(self.db, self.csv.with_suffix(".new.csv"), changed)
        run_dev_tests(self.db, changed)
        self.assertEqual(run.call_count, 6)
        with transaction(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM bundles").fetchone()[0], 2)

    @patch("app.grading.batch.run_answer")
    def test_interrupted_run_keeps_finished_answers_and_hides_partial_export(self, run):
        split_answers(self.db, 11, self.bundle)
        run.side_effect = [self.run_fake("", {}), RuntimeError("Docker")]
        with self.assertRaises(RuntimeError):
            run_dev_tests(self.db, self.bundle)
        with self.assertRaises(ValueError):
            export_tests(self.db, self.csv, self.bundle)
        self.assertFalse(self.csv.exists())
        run.side_effect = self.run_fake
        report = run_dev_tests(self.db, self.bundle)
        self.assertEqual((report["executed"], report["reused"]), (2, 1))
        self.assertEqual(export_tests(self.db, self.csv, self.bundle)["rows"], 6)
