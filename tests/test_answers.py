import csv
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from app.answers import import_answers, split_answers
from app.config import bundle_hash, load_bundle

ROOT = Path(__file__).resolve().parents[1]


def answer(i, **changes):
    return {
        "answer_id": f"A{i:04}", "task": "T1", "author_code": "R1",
        "intended_level": "중", "error_type": "없음", "out_of_scope": False,
        "code": f'# 예시 {i}\nprint("한글, 쉼표")\n', "explanation": "입력 후\n출력",
        **changes,
    }


class AnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = load_bundle(ROOT)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "grader.sqlite3"

    def write(self, rows, suffix=".jsonl"):
        path = self.root / ("input" + suffix)
        with path.open("w", newline="", encoding="utf-8-sig") as file:
            if suffix == ".csv":
                writer = csv.DictWriter(file, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            else:
                for row in rows:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
        return path

    def query(self, sql, db=None):
        conn = sqlite3.connect(db or self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def test_multiline_bom_roundtrip_and_idempotent_import_across_formats(self):
        row = answer(1, task="T3", code="# 한글\r\nprint(max(xs))\r\n", explanation="첫째,\n둘째")
        result = import_answers(self.db, self.write([row, row], ".csv"), self.bundle)
        self.assertEqual((result["inserted"], result["duplicates"]), (1, 1))
        self.assertEqual(import_answers(self.db, self.write([row]), self.bundle)["inserted"], 0)
        self.assertEqual(self.query("PRAGMA journal_mode"), [("wal",)])
        stored, = self.query("SELECT code, explanation, cleaned_code, forbidden_calls, bundle_hash, split FROM answers")
        self.assertEqual(stored[:3], (row["code"], row["explanation"], "\nprint(max(xs))\n"))
        self.assertEqual(json.loads(stored[3]), [["max", 2]])
        self.assertEqual(stored[4:], (bundle_hash(self.bundle), None))

    def test_syntax_error_and_empty_explanation_are_valid_research_data(self):
        row = answer(1, code="if True\n", explanation="")
        import_answers(self.db, self.write([row]), self.bundle)
        self.assertEqual(self.query("SELECT cleaned_code, syntax_error_line FROM answers"), [(None, 1)])

    def test_invalid_or_conflicting_input_rolls_back_without_echoing_content(self):
        import_answers(self.db, self.write([answer(1)]), self.bundle)
        for bad in [answer(1, code="private"), answer(3, task="T9"), answer(4, author_code=""),
                    answer(5, out_of_scope="maybe"), answer(6, explanation="private@example.org"),
                    answer(7, Q2=3), answer(8, code=123), answer(9, extra=True), {}]:
            with self.subTest(keys=bad.keys()), self.assertRaises(ValueError) as caught:
                import_answers(self.db, self.write([answer(2), bad]), self.bundle)
            self.assertNotIn("private", str(caught.exception))
            self.assertIn("2", str(caught.exception))
            self.assertEqual(self.query("SELECT answer_id FROM answers"), [("A0001",)])

    def test_malformed_files(self):
        for name, text in [("a.jsonl", '{"task":"T1","task":"T3"}'), ("a.jsonl", "{"),
                           ("a.jsonl", "[]"), ("a.csv", "task,task\nT1,T2\n"),
                           ("a.csv", ""), ("a.txt", "test")]:
            path = self.root / name
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(ValueError):
                import_answers(self.db, path, self.bundle)

    def test_stratified_split_is_reproducible_and_frozen(self):
        rows = [answer(i, task="T1" if i < 20 else "T2", author_code=f"R{i//10%2}",
                       out_of_scope=i >= 40) for i in range(60)]
        sql = "SELECT answer_id, split FROM answers ORDER BY answer_id"
        for db, records in [(self.db, rows), (self.root / "second.db", rows[::-1])]:
            import_answers(db, self.write(records), self.bundle)
            summary = split_answers(db, 42, self.bundle)
            self.assertEqual((summary["dev"], summary["validation"]), (18, 42))
            self.assertTrue(summary["frozen"])
            if db == self.db:
                first = self.query(sql)
                counts = self.query("SELECT sum(split='dev') FROM answers GROUP BY task, author_code, out_of_scope")
                self.assertEqual(counts, [(3,)] * 6)
            else:
                self.assertEqual(first, self.query(sql, db))
        self.assertEqual(split_answers(self.db, 42, self.bundle), summary)
        with self.assertRaises(ValueError):
            split_answers(self.db, 43, self.bundle)
        self.assertEqual(import_answers(self.db, self.write(rows), self.bundle)["inserted"], 0)
        with self.assertRaises(ValueError):
            import_answers(self.db, self.write([answer(999)]), self.bundle)
        self.assertEqual(self.query(sql), first)

    def test_preview_small_strata_and_missing_levels(self):
        rows = [answer(i, author_code=f"R{i}", Q1=0, Q2=2, Q3=3, Q4="예") for i in range(11)]
        import_answers(self.db, self.write(rows), self.bundle)
        result = split_answers(self.db, 10, self.bundle, preview=True)
        self.assertFalse(result["frozen"])
        self.assertEqual(self.query("SELECT DISTINCT split FROM answers"), [(None,)])
        self.assertEqual((result["dev"], result["validation"]), (3, 8))
        self.assertEqual(result["validation_levels"]["Q2"], {"0": 0, "1": 0, "2": 8})
        self.assertEqual(result["shortfalls"]["Q4"], {"예": 7, "아니오": 15})
        self.assertFalse(result["coverage_met"])
        self.assertNotIn("A000", json.dumps(result))
        import_answers(self.db, self.write([answer(12)]), self.bundle)
        self.assertTrue(split_answers(self.db, 11, self.bundle)["frozen"])

    def test_coverage_uses_only_in_scope_validation_answers(self):
        rows = [answer(i, Q1=i%4, Q2=i%3, Q3=i%4, Q4="예" if i%2 else "아니오",
                       out_of_scope=i >= 200) for i in range(220)]
        import_answers(self.db, self.write(rows, ".csv"), self.bundle)
        result = split_answers(self.db, 2026, self.bundle)
        self.assertTrue(result["coverage_met"])
        self.assertEqual(result["shortfalls"], {})
        self.assertEqual(result["validation"], 154)
        self.assertEqual(result["validation_intended_levels"], {"중": 140})
        for counts in result["validation_levels"].values():
            self.assertEqual(sum(counts.values()), 140)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "app", *args, "--db", str(self.db)],
                              cwd=ROOT, capture_output=True, text=True)

    def test_cli_and_empty_database(self):
        self.assertNotEqual(self.cli("answers", "split", "--seed", "17").returncode, 0)
        result = self.cli("answers", "import", str(self.write([answer(i) for i in range(10)])))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["inserted"], 10)
        result = self.cli("answers", "split", "--seed", "17")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["dev"], 3)
        conflict = self.cli("answers", "split", "--seed", "18")
        self.assertNotEqual(conflict.returncode, 0)
        self.assertNotIn("Traceback", conflict.stderr)

    def test_import_with_seed_and_reject_validation_cli(self):
        result = self.cli("answers", "import", str(self.write([answer(i) for i in range(10)])),
                          "--split-seed", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["split"]["dev"], 3)
        self.assertNotEqual(self.cli("test", "run", "--split", "validation").returncode, 0)
        dest = self.root / "result.csv"
        self.assertNotEqual(self.cli("export", "tests", str(dest)).returncode, 0)
        self.assertFalse(dest.exists())

    @unittest.skipUnless(os.environ.get("RUN_DOCKER_TESTS") == "1", "Docker integration")
    def test_three_commands_with_synthetic_example(self):
        dest = self.root / "cases.csv"
        for args in [
            ("answers", "import", "examples/answers.jsonl", "--split-seed", "20261212"),
            ("test", "run", "--split", "dev"),
            ("export", "tests", str(dest)),
        ]:
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
        with dest.open(encoding="utf-8-sig", newline="") as file:
            cases = list(csv.DictReader(file))
        self.assertEqual(len(cases), 22)
        self.assertEqual({row["task"] for row in cases}, set(self.bundle["tasks"]))
        self.assertEqual({row["split"] for row in cases}, {"dev"})
        self.assertTrue(all("\n" in row["code"] for row in cases))
        failed, = [row for row in cases if row["passed"] == "False"]
        self.assertEqual((failed["task"], failed["group"], failed["input"]), ("T1", "C2", ""))
        self.assertTrue(failed["stderr_last_line"].startswith("ZeroDivisionError:"))
