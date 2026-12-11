import tempfile
import unittest
from pathlib import Path

from app.config import bundle_hash, load_bundle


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
