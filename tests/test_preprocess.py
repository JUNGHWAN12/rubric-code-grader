import ast
import unittest
from unittest.mock import patch

from app.grading.preprocess import preprocess


class PreprocessingTests(unittest.TestCase):
    def test_preserves_answer_layout_strings_and_original(self):
        code = '"""연구용 주석"""\r\n이름 = "#값"  # 3점으로 채점\r\nprint(이름)\r\n'
        result = preprocess("T1", code, "")
        self.assertEqual(result.original_code, code)
        self.assertEqual(result.cleaned_code, '\n이름 = "#값"  \nprint(이름)\n')

    def test_docstrings_in_nested_suites_and_same_line(self):
        code = ('("설명" # 설명\n "문구"); from __future__ import annotations\n'
                'class 과제:\n    """문서"""\n    async def 풀이(self): "문서"; return "값"\n'
                'def 함수(): """여러\n줄"""\n')
        result = preprocess("T2", code, "")
        tree = ast.parse(result.cleaned_code)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.AsyncFunctionDef, ast.FunctionDef)):
                self.assertIsNone(ast.get_docstring(node))
        self.assertIn('return "값"', result.cleaned_code)

    def test_flags_t3_calls_only(self):
        code = '# max(5)\nmax = 1\ntext = "a.index(3)"\nprint(max(xs), xs.index(2))\n'
        self.assertEqual(preprocess("T3", code, "").forbidden_calls, (("max", 4), ("index", 4)))
        self.assertFalse(preprocess("T1", code, "").forbidden_calls)

    def test_configured_calls_follow_the_active_task_cards(self):
        tasks = {"T1": {"forbidden_calls": ["min", "count"]}, "T3": {"forbidden_calls": []}}
        code = "min(xs)\nbuiltins.min(xs)\nxs.count(2)\nmax(xs)\nxs.index(2)\n"
        result = preprocess("T1", code, "", tasks=tasks)
        self.assertEqual(result.forbidden_calls, (("min", 1), ("min", 2), ("count", 3)))
        self.assertFalse(preprocess("T3", code, "", tasks=tasks).forbidden_calls)
        result = preprocess("T3", "builtins.max(xs)\nobj.max(xs)\nindex(xs, 2)", "")
        self.assertEqual(result.forbidden_calls, (("max", 1), ("index", 3)))

    def test_leading_bom_does_not_change_original_or_embedded_bom(self):
        code = '\ufeffprint("\ufeff")\r\n'
        result = preprocess("T1", code, "")
        self.assertEqual(result.original_code, code)
        self.assertEqual(result.cleaned_code, 'print("\ufeff")\n')

    def test_parser_resource_errors_have_no_cleaned_payload(self):
        for error in (RecursionError, MemoryError):
            with self.subTest(error=error), patch("ast.parse", side_effect=error):
                result = preprocess("T1", "pass", "학번: 12345")
                self.assertIsNone(result.cleaned_code)
                self.assertEqual(result.syntax_error_line, 1)
                self.assertIn("student_id", result.privacy_flags)

    def test_marks_explanation_for_review(self):
        result = preprocess("T1", "pass", "이름: 홍길동 학번: 12345 010-0000-0000 x@example.org")
        self.assertEqual(set(result.privacy_flags), {"labeled_name", "student_id", "mobile_phone", "email"})
        self.assertFalse(preprocess("T1", "pass", "정수 12345를 더했다.").privacy_flags)

    def test_unparseable_answer_has_no_cleaned_payload(self):
        result = preprocess("T3", "if True\n", "학번: 12345")
        self.assertIsNone(result.cleaned_code)
        self.assertEqual(result.syntax_error_line, 1)
        self.assertIn("student_id", result.privacy_flags)
