import json
import tempfile
import unittest
from pathlib import Path

from app.config import bundle_hash, load_bundle, spec_hash, worker_spec


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "config"
        (self.config / "tasks").mkdir(parents=True)
        for number in range(1, 5):
            (self.config / "tasks" / f"T{number}.yaml").write_text(f"title: 과제 {number}\n", encoding="utf-8")
        (self.config / "question_spec.yaml").write_text("version: '0.1'\n", encoding="utf-8")
        self.rubric = self.config / "rubric.yaml"
        self.rubric.write_text("item: Q2\nlevels: [낮음, 높음]\n", encoding="utf-8")

    def test_hash_ignores_mapping_order_and_comments_but_preserves_level_order(self):
        bundle = load_bundle(self.root)
        self.assertEqual(set(bundle["tasks"]), {"T1", "T2", "T3", "T4"})
        digest = bundle_hash(bundle)
        self.rubric.write_text("levels: [낮음, 높음]\nitem: Q2 # 평가\n", encoding="utf-8")
        self.assertEqual(bundle_hash(load_bundle(self.root)), digest)
        self.rubric.write_text("levels: [높음, 낮음]\nitem: Q2\n", encoding="utf-8")
        self.assertNotEqual(bundle_hash(load_bundle(self.root)), digest)

    def test_invalid_or_missing_files_identify_the_source(self):
        for content in ("", "key: 1\nkey: 2", "levels: [", "value: .nan"):
            with self.subTest(content=content):
                self.rubric.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "rubric.yaml"):
                    load_bundle(self.root)
        self.rubric.unlink()
        with self.assertRaises(FileNotFoundError):
            load_bundle(self.root)


class ResearchBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[1]
        cls.bundle = load_bundle(cls.root)

    def test_task_cards_match_appendix_a(self):
        source = (self.root / "docs/rubric/v0.1.md").read_text(encoding="utf-8")
        appendix = source.split("### 테스트 (기본 9개·경계 13개)")[1].split("### 원문")[0]
        expected = []
        for line in appendix.splitlines():
            if line.startswith("| T"):
                task, group, value, output, _ = [part.strip().strip("`") for part in line.strip("|").split("|")]
                expected.append((task, group, "" if value == "(빈 줄)" else value, output))
        actual = []
        for key, card in self.bundle["tasks"].items():
            self.assertEqual(card["id"], key)
            self.assertEqual(len(card["steps"]), 3)
            self.assertEqual(card["forbidden_calls"], ["max", "index"] if key == "T3" else [])
            for group, label in [("C1", "기본"), ("C2", "경계")]:
                for case in card["tests"][group]:
                    actual.append((key, label, case["input"], case["expected"]))
        self.assertEqual(actual, expected)
        self.assertEqual(sum(row[1] == "기본" for row in actual), 9)
        self.assertEqual(sum(row[1] == "경계" for row in actual), 13)

    def test_worker_spec_excludes_reference_material(self):
        generated = worker_spec(self.bundle)
        saved = json.loads((self.root / "worker/src/spec.json").read_text(encoding="utf-8"))
        self.assertEqual(generated, saved)
        self.assertEqual(saved["spec_hash"], spec_hash(saved))
        self.assertEqual(saved["version"], "0.1")
        for card in saved["tasks"].values():
            self.assertEqual(set(card), {"description", "steps"})
        questions = saved["questions"]
        self.assertEqual(questions["Q2"]["inputs"], ["code"])
        self.assertEqual(questions["Q4"]["inputs"], ["description", "explanation"])
        for item in ("G", "Q4"):
            self.assertEqual(set(questions[item]["criteria"]), {"true", "false"})
        for item, count in [("Q1", 4), ("Q2", 3), ("Q3", 4), ("Q4", 2)]:
            levels = self.bundle["rubric"][item]["levels"]
            self.assertEqual(len(levels), count)
            self.assertEqual(len(questions[item]["criteria"]), count)
            self.assertTrue(all(level["hint"] and level["description"] for level in levels.values()))
