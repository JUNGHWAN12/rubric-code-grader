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
MEMORY = 128 * 1024 * 1024


def limit_child():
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
    # A file-size limit bounds output even if the child never terminates.
    with os.fdopen(os.memfd_create("output"), "w+b") as output:
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code],
                input=(value + "\n").encode(),
                stdout=output,
                stderr=subprocess.DEVNULL,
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
    return {
        "output": data[:MAX_OUTPUT].decode(errors="replace"),
        "error": error,
        "elapsed_ms": round((time.monotonic() - start) * 1000),
    }


def main():
    # Keep the supervisor's descriptors (including the result pipe) private.
    pr_set_dumpable = 4
    if ctypes.CDLL(None).prctl(pr_set_dumpable, 0, 0, 0, 0) != 0:
        raise RuntimeError("Cannot isolate supervisor descriptors")
    request = json.load(sys.stdin)
    code = request["code"]
    deadline = time.monotonic() + 5
    try:
        compile(code, "<answer>", "exec")
    except (SyntaxError, ValueError):
        results = [{"error": "syntax_error", "output": "", "elapsed_ms": 0} for _ in request["inputs"]]
    else:
        results = [run_case(code, value, deadline) for value in request["inputs"]]
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
