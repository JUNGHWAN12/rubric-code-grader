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
                if key == "T3":
                    failed = [case["input"] for case in result["C2"]["cases"] if not case["passed"]]
                    self.assertEqual(failed, ["5", "7 7 1", "-3 -1 -8"])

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
