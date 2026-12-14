"""Case wall times exclude container creation and include Python startup."""

from statistics import median


SLOW_MS = 600


def timing_summary(cases):
    elapsed = [(case.get("error"), case["elapsed_ms"]) for case in cases if "elapsed_ms" in case]
    normal = [ms for error, ms in elapsed if error is None]
    failed = [ms for error, ms in elapsed if error == "runtime_error"]
    base = median(normal) if normal else None
    failure = median(failed) if failed else None
    return {
        "cases": len(elapsed),
        "slow_threshold_ms": SLOW_MS,
        "slow_cases": sum(ms > SLOW_MS for _, ms in elapsed),
        "normal_median_ms": base,
        "runtime_error_median_ms": failure,
        "runtime_error_max_ms": max(failed, default=None),
        "runtime_error_within_2x": failure <= 2 * base if base and failure is not None else None,
    }
