"""Container entry point. The host sends source and inputs, never expected outputs."""

import ctypes
import json
import os
import resource
import signal
import subprocess
import sys
import time


MAX_OUTPUT = 16 * 1024
MAX_ERROR_LINE = 200
MEMORY = 128 * 1024 * 1024


def limit_child():
    # Only the supervisor should ignore SIGINT.
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    # Apply hard limits even with rootless Docker on hosts without delegated cgroups.
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (1, 1))
    resource.setrlimit(resource.RLIMIT_NPROC, (1, 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT + 1, MAX_OUTPUT + 1))


def run_case(code, value, deadline):
    start = time.monotonic()
    if start >= deadline:
        return {"output": "", "error": "timeout", "elapsed_ms": 0}
    error = None
    # RLIMIT_FSIZE bounds both streams even if the child never terminates.
    with (
        os.fdopen(os.memfd_create("output"), "w+b") as output,
        os.fdopen(os.memfd_create("stderr"), "w+b") as stderr,
    ):
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code],
                input=(value + "\n").encode(),
                stdout=output,
                stderr=stderr,
                env={"LC_ALL": "C.UTF-8"},
                timeout=min(1, deadline - start),
                preexec_fn=limit_child,
            )
            if result.returncode in (-signal.SIGKILL, -signal.SIGXCPU):
                error = "timeout"
            elif result.returncode:
                error = "runtime_error"
        except subprocess.TimeoutExpired:
            error = "timeout"
        output.seek(0)
        data = output.read(MAX_OUTPUT + 1)
        if len(data) > MAX_OUTPUT:
            error = "output_limit"
        case = {
            "output": data[:MAX_OUTPUT].decode(errors="replace"),
            "error": error,
            "elapsed_ms": round((time.monotonic() - start) * 1000),
        }
        if error == "runtime_error":
            stderr.seek(0)
            lines = stderr.read(MAX_OUTPUT + 1).splitlines()
            if lines:
                # Keep the exception name at the start and omit partial UTF-8 characters.
                case["stderr_last_line"] = lines[-1][:MAX_ERROR_LINE].decode(errors="ignore")
        return case


def main():
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Keep the supervisor's descriptors (including the result pipe) private.
    pr_set_dumpable = 4
    if ctypes.CDLL(None).prctl(pr_set_dumpable, 0, 0, 0, 0) != 0:
        raise RuntimeError("Cannot isolate supervisor descriptors")
    request = json.load(sys.stdin)
    code = request["code"]
    deadline = time.monotonic() + 5
    try:
        compile(code, "<answer>", "exec")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        results = [{"error": "syntax_error", "output": "", "elapsed_ms": 0} for _ in request["inputs"]]
    else:
        results = [run_case(code, value, deadline) for value in request["inputs"]]
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
