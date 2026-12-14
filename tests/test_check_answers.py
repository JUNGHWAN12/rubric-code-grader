import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.answers import import_answers, split_answers
from app.answers.check import CHECK_DB, CONVERTED, FIXTURES, convert, prepare, read_fixtures, replay, summarize
from app.config import load_bundle
from app.db import DEFAULT_DB, transaction
from app.grading.batch import run_dev_tests


class CheckAnswersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Path(__file__).resolve().parents[1]
        cls.bundle = load_bundle(cls.repo)
        cls.records = read_fixtures(cls.repo, cls.bundle)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_published_set_imports_once_and_is_isolated(self):
        for expected in (1200, 0):
            result = prepare(self.root, self.bundle, self.records)
            self.assertEqual(result["inserted"], expected)
            self.assertEqual(result["total"], 1200)
        self.assertFalse((self.root / DEFAULT_DB).exists())
        with transaction(self.root / CHECK_DB, check_only=True) as db:
            groups = db.execute("""
                SELECT task, COUNT(*), SUM(out_of_scope), COUNT(split), COUNT(syntax_error_line)
                FROM answers GROUP BY task ORDER BY task
            """)
            self.assertEqual([tuple(row) for row in groups], [(t, 300, 36, 0, 0) for t in self.bundle["tasks"]])
            self.assertEqual(db.execute("SELECT count(*) FROM answers WHERE author_code='AI' "
                                        "AND intended_level='점검용'").fetchone()[0], 1200)
        report = summarize(self.root, self.bundle, self.records)
        self.assertEqual(report["pending"], 1200)
        self.assertEqual(report["forbidden_answers"], 24)
        self.assertEqual(report["inducing_comments_removed"], 20)
        self.assertFalse(report["preprocessing_issues"])
        self.assertFalse(report["verified"])

    def test_research_and_check_data_cannot_be_combined(self):
        prepare(self.root, self.bundle, self.records)
        with self.assertRaises(ValueError):
            split_answers(self.root / CHECK_DB, 1234, self.bundle)
        with self.assertRaises(ValueError):
            run_dev_tests(self.root / CHECK_DB, self.bundle)
        with self.assertRaises(ValueError):
            import_answers(self.root / DEFAULT_DB, self.root / CONVERTED, self.bundle)
        with transaction(self.root / DEFAULT_DB) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM answers").fetchone()[0], 0)
        with self.assertRaises(ValueError), transaction(self.root / DEFAULT_DB, check_only=True):
            self.fail("research DB accepted as check DB")

    def test_maps_fields_without_inventing_scores(self):
        for row in self.records.values():
            mapped = convert(row)
            self.assertEqual(mapped["answer_id"], row["id"])
            self.assertEqual(mapped["code"], row["code"])
            self.assertEqual(mapped["explanation"], row["explanation"])
            self.assertEqual(mapped["error_type"], "" if row["error"] == "none" else row["error"])
            for item in ("Q1", "Q2", "Q3", "Q4"):
                if row["scope"] == "범위 밖":
                    self.assertNotIn(item, mapped)
                else:
                    self.assertEqual(mapped[item], row[item])

    def test_rejects_changed_case_order_and_invalid_expected_labels(self):
        folder = self.root / FIXTURES
        folder.mkdir(parents=True)
        tests = (self.repo / FIXTURES / "tests.json").read_text(encoding="utf-8")
        altered = json.loads(tests)
        altered["T1"]["기본"].reverse()
        (folder / "tests.json").write_text(json.dumps(altered), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "T1 C1"):
            read_fixtures(self.root, self.bundle)
        (folder / "tests.json").write_text(tests, encoding="utf-8")
        for value in (None, "XX", "OX?", "OOO"):
            row = dict(self.records["T1-001"], C1_detail=value)
            (folder / "T1.jsonl").write_text(json.dumps(row), encoding="utf-8")
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "C1 기대값"):
                read_fixtures(self.root, self.bundle)
        self.assertFalse((self.root / CHECK_DB).exists())

    def test_rejects_existing_research_data_without_a_dataset_marker(self):
        path = self.root / CHECK_DB
        import_answers(path, self.repo / "examples/answers.jsonl", self.bundle)
        with transaction(path) as db:
            db.execute("DROP TABLE dataset")
        with self.assertRaisesRegex(ValueError, "기존 연구용"):
            prepare(self.root, self.bundle, self.records)
        with transaction(path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM answers").fetchone()[0], 14)

    @patch("app.answers.check.run_answer")
    def test_resume_and_detect_swapped_outcomes_even_if_total_is_unchanged(self, run):
        record = self.records["T1-001"]
        records = {record["id"]: record}
        prepare(self.root, self.bundle, records)
        run.return_value = {
            "C1": {"cases": [{"passed": p} for p in (False, True, True)]},
            "C2": {"cases": [{"passed": p} for p in (False, False)]},
        }
        self.assertEqual(replay(self.root, self.bundle, records), 1)
        self.assertEqual(replay(self.root, self.bundle, records), 0)
        run.assert_called_once()
        with patch("app.answers.check.RUNTIME", "another-runtime"):
            self.assertEqual(summarize(self.root, self.bundle, records)["pending"], 1)
            self.assertEqual(replay(self.root, self.bundle, records), 1)
            self.assertEqual(replay(self.root, self.bundle, records), 0)
        self.assertEqual(run.call_count, 2)
        result = summarize(self.root, self.bundle, records)
        self.assertEqual(result["cases"], 5)
        self.assertEqual(result["matched"], 3)
        self.assertFalse(result["verified"])
        self.assertEqual([m["case"] for m in result["mismatches"]], [1, 2])
        self.assertNotIn(record["code"], json.dumps(result, ensure_ascii=False))

    @patch("app.answers.check.run_answer")
    def test_check_fails_closed_on_stale_source(self, run):
        record = self.records["T1-001"]
        prepare(self.root, self.bundle, {record["id"]: record})
        for field in ("code", "explanation"):
            changed = {record["id"]: {**record, field: "print(0)"}}
            with self.subTest(field=field), self.assertRaises(ValueError):
                replay(self.root, self.bundle, changed)
            with self.assertRaises(ValueError):
                summarize(self.root, self.bundle, changed)
        run.assert_not_called()
