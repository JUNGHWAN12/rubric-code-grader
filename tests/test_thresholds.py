import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.answers import import_answers
from app.config import bundle_hash, load_bundle, worker_spec
from app.db import transaction
from app.judges.client import MODELS
from app.research.analysis import export_analysis
from app.research.thresholds import threshold_table, write_table

ROOT = Path(__file__).resolve().parents[1]


class ThresholdTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("app.research.locking.LOCK_PATH", self.folder / "lock.json"))
        self.path = self.folder / "research.db"
        self.bundle = load_bundle(ROOT)
        self.digest = bundle_hash(self.bundle)
        self.spec = worker_spec(self.bundle)["spec_hash"]
        source = self.folder / "answers.jsonl"
        answers = [
            dict(answer_id=f"answer-{i:02d}", task="T1", author_code="private-author",
                 intended_level="상", error_type="", out_of_scope=i >= 13,
                 code="print('private-code')", explanation="private-explanation",
                 Q1=2, Q2=1, Q3="", Q4="예") for i in range(20)]
        source.write_text("".join(json.dumps(row) + "\n" for row in answers), encoding="utf-8")
        import_answers(self.path, source, self.bundle, split_seed=13)
        with transaction(self.path) as db:
            self.ids = [r[0] for r in db.execute(
                "SELECT answer_id FROM answers WHERE split='dev' ORDER BY out_of_scope, answer_id")]
            self.hidden = db.execute("SELECT answer_id FROM answers WHERE split='validation' LIMIT 1").fetchone()[0]
            self.assertEqual([r[0] for r in db.execute(
                "SELECT out_of_scope FROM answers WHERE split='dev' ORDER BY out_of_scope")], [0]*4 + [1]*2)

    def batch(self, model=MODELS[0], run=1, gate=(0.2, 0.79999, 0.8, None, 0.8, 0.2)):
        with transaction(self.path) as db:
            for i, (key, yes) in enumerate(zip(self.ids, gate, strict=True)):
                for item, level in {"G": "예" if yes and yes > .5 else "아니오",
                                    "Q1": "1" if i == 1 else "2", "Q2": "1", "Q3": "3", "Q4": "예"}.items():
                    review = None
                    response = {"spec_hash": self.spec, "raw_response": {"private": "DO-NOT-EXPORT"},
                                "elapsed_ms": 15, "usage": {"cost": 0.003, "prompt_tokens": 100},
                                "provider": "=UNSAFE()", "model_returned": model}
                    confidence = [0.8, 0.79999, 0.9, 1.0, 0.85, 0.9][i]
                    if item == "G":
                        if yes is None:
                            review, level, confidence = "refusal", None, None
                        else:
                            response["p_yes"] = yes
                            confidence = max(yes, 1 - yes)
                    if item == "Q2" and i == 0:
                        review, level, confidence = "tie", None, 0.5
                    db.execute("""
                        INSERT INTO judge_attempts
                            (answer_id, item, model, run, bundle_hash, state, level, confidence, response, review)
                        VALUES (?, ?, ?, ?, ?, 'final', ?, ?, ?, ?)
                    """, (key, item, model, run, self.digest, level, confidence, json.dumps(response), review))

    def table(self, **kwargs):
        return threshold_table(self.path, self.bundle, gates=[0.8], cutoffs=[0.8, 0.7], **kwargs)

    def test_both_edges_and_same_run(self):
        self.batch()
        result = self.table()["models"][MODELS[0]]
        gate, = result["gates"]
        self.assertEqual((gate["tp"], gate["fp"], gate["tn"], gate["fn"]), (1, 1, 2, 1))
        self.assertEqual((gate["detection_rate"], gate["false_positive_rate"]), (.5, 1/3))
        self.assertEqual(gate["unavailable"], 1)
        loose, strict = [r for r in result["items"] if r["item"] == "Q1"]
        self.assertEqual((loose["coverage"], loose["accuracy"]), (.5, .5))
        self.assertEqual((strict["coverage"], strict["accuracy"]), (2/6, 1))
        self.assertEqual((strict["labeled"], strict["outside_auto"], strict["manual"]), (1, 1, 4))
        self.batch(run=2, gate=(1, 1, 1, 1, 1, 1))
        double = self.table()["models"][MODELS[0]]["items"][0]
        self.assertEqual((double["automatic"], double["total"]), (3, 12))
        self.assertEqual(self.table(runs=1)["models"][MODELS[0]], result)

    def test_reviews_missing_labels_and_bins(self):
        self.batch()
        result = self.table()["models"][MODELS[0]]
        self.assertEqual(result["reviews"], {"refusal": 1, "tie": 1})
        bins = [r for r in result["confidence_bins"] if r["item"] == "Q1"]
        self.assertEqual(sum(r["count"] for r in bins), 4)
        self.assertEqual(bins[-1]["count"], 1)
        self.assertEqual(next(r for r in bins if r["low"] == .8)["agreement"], 1)
        self.assertEqual(next(r for r in bins if r["low"] == .7)["agreement"], 0)
        self.assertIsNone(bins[0]["agreement"])
        q2, q3 = [r for r in result["items"] if r["item"] in ("Q2", "Q3") and r["threshold"] == .8]
        self.assertEqual(q2["automatic"], 1)
        self.assertEqual(q3["unlabeled_auto"], 1)
        self.assertIsNone(q3["accuracy"])
        self.assertIsNone(q2["accuracy"])

    def test_compare_both_goals(self):
        self.batch()
        result = threshold_table(self.path, self.bundle, gates=[0.8, 0.9], cutoffs=[0.6, 0.7, 0.8],
                                 target_accuracy=0.5, target_coverage=2/6)
        rows = result["models"][MODELS[0]]["items"]
        q1 = [r for r in rows if r["item"] == "Q1" and r["gate"] == 0.8]
        self.assertEqual([r["best_coverage_at_accuracy"] for r in q1], [True, True, False])
        self.assertEqual([r["best_accuracy_at_coverage"] for r in q1], [False, False, True])
        for row in rows:
            if row["item"] == "Q3":
                self.assertFalse(row["best_coverage_at_accuracy"] or row["best_accuracy_at_coverage"])
        with self.assertRaises(ValueError):
            self.table(target_coverage=1.01)

    def test_external_labels_separate_and_strict(self):
        self.batch()
        path = self.folder / "reference.csv"
        lines = ["answer_id,G,Q1,Q2,Q3,Q4"] + [f"{key},아니오,1,1,,예" for key in self.ids]
        path.write_text("\n".join(lines), encoding="utf-8-sig")
        result = self.table(reference=path)
        self.assertEqual(result["reference"], "external")
        model = result["models"][MODELS[0]]
        self.assertIsNone(model["gates"][0]["detection_rate"])
        self.assertEqual(model["items"][1]["accuracy"], 0)
        output = self.folder / "analysis.csv"
        export_analysis(self.path, output, self.bundle, reference=path)
        with output.open(encoding="utf-8-sig") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 30)
        self.assertEqual({r["reference_level"] for r in rows if r["item"] == "Q1"}, {"1"})
        self.assertEqual({r["reference_level"] for r in rows if r["item"] == "Q3"}, {""})
        self.assertEqual(rows[0]["provider"], "'=UNSAFE()")
        self.assertEqual(float(rows[0]["estimated_input_usd"]), 0.0000042)
        self.assertEqual(rows[0]["cost_usd"], "0.003")
        self.assertNotIn("private", output.read_text())
        self.assertNotIn("DO-NOT-EXPORT", output.read_text())
        with self.assertRaises(FileExistsError):
            export_analysis(self.path, output, self.bundle)
        for bad in (lines[:-1], lines + [lines[-1]], lines + [f"{self.hidden},예,,,,"],
                    lines[:-1] + [lines[-1].replace(",1,1,", ",1,4,")]):
            path.write_text("\n".join(bad), encoding="utf-8-sig")
            with self.assertRaises(ValueError):
                self.table(reference=path)

    def test_local_reviews_and_hidden_records(self):
        self.batch()
        self.batch(MODELS[1], gate=(1,)*6)
        with transaction(self.path) as db:
            db.execute("INSERT INTO judge_reviews VALUES (?, ?, 'syntax_error')", (self.ids[0], self.digest))
            db.execute("DELETE FROM judge_attempts WHERE answer_id=?", (self.ids[0],))
            db.execute("""INSERT INTO judge_attempts
                (answer_id, item, model, run, bundle_hash, state, response)
                VALUES (?, 'G', ?, 42, ?, 'final', 'bad')""", (self.hidden, MODELS[2], self.digest))
            db.execute("UPDATE judge_attempts SET model_changed=1 WHERE model=? AND item='G'", (MODELS[0],))
        report = self.table()
        self.assertEqual(report["answer_reviews"], 1)
        self.assertEqual(set(report["models"]), set(MODELS[:2]))
        self.assertEqual(report["models"][MODELS[0]]["model_changes"], 5)
        self.assertEqual(report["models"][MODELS[1]]["items"][0]["automatic"], 0)
        self.assertEqual(report["models"][MODELS[0]]["items"][0]["total"], 6)
        path = self.folder / "report.csv"
        write_table(report, path)
        with self.assertRaises(FileExistsError):
            write_table(report, path)
        text = path.read_text(encoding="utf-8-sig")
        for secret in ["private", "answer-", "DO-NOT-EXPORT"]:
            self.assertNotIn(secret, text + json.dumps(report))
        output = self.folder / "analysis.csv"
        export_analysis(self.path, output, self.bundle, models=MODELS[:1])
        self.assertNotIn(self.hidden, output.read_text())
        with output.open(encoding="utf-8-sig") as file:
            self.assertEqual(sum(r["review_reason"] == "syntax_error" for r in csv.DictReader(file)), 5)

    def test_incomplete_or_missing_data_and_invalid_probabilities(self):
        with self.assertRaises(ValueError):
            self.table()
        self.batch()
        for gate in [-1, 1.1, float("nan"), float("inf")]:
            with self.assertRaises(ValueError):
                threshold_table(self.path, self.bundle, gates=[gate])
        with transaction(self.path) as db:
            db.execute("UPDATE judge_attempts SET state='failed' WHERE id=1")
        with self.assertRaisesRegex(ValueError, "관문 판정"):
            self.table()
        output = self.folder / "partial.csv"
        with self.assertRaises(ValueError):
            export_analysis(self.path, output, self.bundle)
        self.assertFalse(output.exists())
        with transaction(self.path) as db:
            db.execute("UPDATE judge_attempts SET state='final', response='{}' WHERE id=1")
        with self.assertRaisesRegex(ValueError, "명세"):
            self.table()
        self.bundle["rubric"]["version"] = "other"
        with self.assertRaisesRegex(ValueError, "판정이 없"):
            self.table()

    def test_only_frozen_research_database_and_no_creation(self):
        path = self.folder / "other.db"
        with self.assertRaises(ValueError):
            threshold_table(path, self.bundle)
        self.assertFalse(path.exists())
        with transaction(path, check_only=True):
            pass
        with self.assertRaisesRegex(ValueError, "점검용"):
            threshold_table(path, self.bundle)
        self.batch()
        with transaction(self.path) as db:
            db.execute("DELETE FROM answer_split")
        with self.assertRaisesRegex(ValueError, "분리"):
            self.table()

    def test_all_review_only_answers_need_explicit_dimensions(self):
        with transaction(self.path) as db:
            db.executemany("INSERT INTO judge_reviews VALUES (?, ?, 'too_large')",
                           [(key, self.digest) for key in self.ids])
        out = self.folder / "reviews.csv"
        with self.assertRaises(ValueError):
            export_analysis(self.path, out, self.bundle)
        report = export_analysis(self.path, out, self.bundle, models=MODELS[:1], runs=2)
        self.assertEqual(report["rows"], 60)
        with out.open(encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                self.assertEqual(row["review_reason"], "too_large")
                self.assertFalse(row["elapsed_ms"] or row["cost_usd"])
