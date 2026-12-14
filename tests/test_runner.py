"""Integration checks require the pinned image. Run with RUN_DOCKER_TESTS=1."""

import os
from pathlib import Path
import unittest

from app.config import load_bundle
from app.grading.runner import run_answer


@unittest.skipUnless(os.environ.get("RUN_DOCKER_TESTS") == "1", "Docker integration")
class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = load_bundle(Path(__file__).resolve().parents[1])["tasks"]

    def test_reference_answers(self):
        for key, task in self.tasks.items():
            with self.subTest(task=key):
                result = run_answer(task["reference"], task)
                for group in ("C1", "C2"):
                    self.assertEqual(result[group]["passed"], len(task["tests"][group]), result)
                if key == "T1":
                    self.assertEqual(result["C2"]["cases"][0]["output"].strip(), "자료 없음")

    def test_runtime_has_readable_bytecode_and_keeps_error_messages(self):
        code = """
import os, sys, traceback
print(sys.dont_write_bytecode, os.access(traceback.__cached__, os.R_OK))
value = input()
if value == "index":
    print([][0])
if value == "notes":
    error = ValueError("bad")
    error.add_note("extra detail")
    raise error
if value == "custom":
    class CustomError(Exception): pass
    raise CustomError("bad")
"""
        cases = [{"input": value, "expected": "True True"}
                 for value in ("ok", "index", "notes", "custom")]
        result = run_answer(code, {"tests": {"C1": cases, "C2": []}})["C1"]["cases"]
        self.assertTrue(result[0]["passed"])
        self.assertEqual([r["error"] for r in result[1:]], ["runtime_error"] * 3)
        self.assertEqual([r["stderr_last_line"] for r in result[1:]], [
            "IndexError: list index out of range", "extra detail", "CustomError: bad"])

    def test_known_wrong_answers(self):
        for key, original, wrong, passed in [
            ("T1", "round(average, 1)", "average", (2, 2)),
            ("T1", "if count == 0:", "if False:", (3, 1)),
            ("T2", "if value %", "if value > 0 and value %", (2, 2)),
            ("T3", "max_value = numbers[0]", "max_value = 0", (2, 2)),
            ("T4", "len(numbers) - 1", "len(numbers)", (0, 1)),
            ("T4", "input()", 'input("입력: ")', (0, 0)),
        ]:
            with self.subTest(key=key, wrong=wrong):
                task = self.tasks[key]
                result = run_answer(task["reference"].replace(original, wrong), task)
                self.assertEqual((result["C1"]["passed"], result["C2"]["passed"]), passed, result)
                if original == "if count == 0:":
                    failure = result["C2"]["cases"][0]
                    self.assertEqual(failure["error"], "runtime_error")
                    self.assertTrue(failure["stderr_last_line"].startswith("ZeroDivisionError:"))
                if key == "T3":
                    failed = [case["input"] for case in result["C2"]["cases"] if not case["passed"]]
                    self.assertEqual(failed, ["5", "7 7 1", "-3 -1 -8"])

    def test_bom_reference(self):
        task = self.tasks["T1"]
        result = run_answer("\ufeff" + task["reference"], task)
        self.assertEqual([result[group]["passed"] for group in ("C1", "C2")], [3, 2])

    def test_supervisor_survives_sigint(self):
        task = self.tasks["T1"]
        code = "import os, signal\nos.kill(os.getppid(), signal.SIGINT)\n" + task["reference"]
        result = run_answer(code, task)
        self.assertEqual([result[group]["passed"] for group in ("C1", "C2")], [3, 2])

    def test_deep_expression_reports_every_case(self):
        result = run_answer("x = 1" + " + 1" * 200_000, self.tasks["T1"])
        for group, count in (("C1", 3), ("C2", 2)):
            cases = result[group]["cases"]
            self.assertEqual([case["error"] for case in cases], ["syntax_error"] * count)

    def test_supervisor_result_pipe_is_private(self):
        code = """
try:
    with open("/proc/1/fd/1", "w"):
        print("unexpected access")
except PermissionError:
    print("PermissionError")
"""
        task = {"tests": {
            "C1": [{"input": "", "expected": "PermissionError"}],
            "C2": [{"input": "", "expected": "something else"}],
        }}
        result = run_answer(code, task)
        for group, passed in (("C1", True), ("C2", False)):
            case, = result[group]["cases"]
            self.assertEqual(case["output"].strip(), "PermissionError")
            self.assertIsNone(case["error"])
            self.assertIs(case["passed"], passed)

    def test_stderr_keeps_only_bounded_last_line_on_failure(self):
        code = """
import sys
print("earlier message", file=sys.stderr)
if input() == "fail":
    raise ValueError("한" * 200)
print("OK")
"""
        task = {"tests": {"C1": [{"input": s, "expected": "OK"} for s in ("fail", "pass")], "C2": []}}
        failed, passed = run_answer(code, task)["C1"]["cases"]
        line = failed["stderr_last_line"]
        self.assertTrue(line.startswith("ValueError: 한"))
        self.assertLessEqual(len(line.encode()), 200)
        self.assertNotIn("\ufffd", line)
        self.assertTrue(passed["passed"])
        self.assertFalse(passed.get("stderr_last_line"))

    def test_limits_and_errors(self):
        code = """
import socket, subprocess
case = input()
if case == "memory":
    bytearray(256 * 1024 * 1024)
elif case == "output":
    print("a" * 50000)
elif case == "write":
    open("/tmp/answer", "w")
elif case == "network":
    socket.create_connection(("192.0.2.1", 80), timeout=0.25)
elif case == "process":
    subprocess.run(["true"], check=True)
elif case == "loop":
    while True:
        pass
else:
    print("   OK   ")
"""
        cases = ["memory", "output", "write", "network", "process", "loop", "normal"]
        task = {"tests": {"C1": [{"input": name, "expected": "OK"} for name in cases], "C2": []}}
        results = run_answer(code, task)["C1"]["cases"]
        self.assertEqual([r["error"] for r in results], [
            "runtime_error", "output_limit", "runtime_error", "runtime_error",
            "runtime_error", "timeout", None,
        ])
        self.assertTrue(results[-1]["passed"])
        self.assertLessEqual(len(results[1]["output"]), 16384)
        syntax = run_answer("if True", task)
        self.assertTrue(all(row["error"] == "syntax_error" for row in syntax["C1"]["cases"]))

    def test_total_budget(self):
        result = run_answer("while True: pass", self.tasks["T3"])
        cases = result["C1"]["cases"] + result["C2"]["cases"]
        self.assertTrue(all(row["error"] == "timeout" for row in cases))
        self.assertEqual(cases[-1]["elapsed_ms"], 0)
