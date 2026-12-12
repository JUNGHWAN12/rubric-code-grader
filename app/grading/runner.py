"""Run one synthetic answer in a disposable Python container."""

import json
from pathlib import Path
import subprocess
from uuid import uuid4


IMAGE = "python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7"


def run_answer(code: str, task: dict) -> dict:
    """Run the task's C1 and C2 cases in order and report each failed case."""
    cases = [(group, case) for group in ("C1", "C2") for case in task["tests"][group]]
    payload = {"code": code.removeprefix("\ufeff"), "inputs": [case["input"] for _, case in cases]}
    name = "rubric-" + uuid4().hex
    sandbox = Path(__file__).with_name("_sandbox.py").read_text(encoding="utf-8")
    command = [
        "docker", "run", "--rm", "--name", name, "--pull=never", "-i",
        "--network=none", "--ipc=none", "--read-only", "--user=65534:65534",
        "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--memory=128m", "--memory-swap=128m", "--cpus=1", "--pids-limit=8",
        "--ulimit=core=0:0", "--ulimit=nofile=64:64",
        IMAGE, "python", "-I", "-B", "-c", sandbox,
    ]
    try:
        # Allow for Docker setup/teardown in addition to the five-second execution budget.
        process = subprocess.run(
            command, input=json.dumps(payload).encode(), capture_output=True, timeout=20,
        )
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        raise
    if process.returncode:
        message = process.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"Docker 실행 실패 ({process.returncode}) {message}")
    results = json.loads(process.stdout)
    groups = {"C1": [], "C2": []}
    for (group, case), result in zip(cases, results, strict=True):
        passed = result["error"] is None and result["output"].strip() == case["expected"]
        groups[group].append({**case, **result, "passed": passed})
    return {
        group: {"passed": sum(row["passed"] for row in rows), "total": len(rows), "cases": rows}
        for group, rows in groups.items()
    }
