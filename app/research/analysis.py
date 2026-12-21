"""One row per planned judgment, including locally reviewed and gated items."""

import csv
from decimal import Decimal
import math

from app.answers.ingest import ITEMS
from app.config import bundle_hash
from app.research.locking import gate_reason
from app.research.results import load_results, references


def _cell(value):
    # Spreadsheet applications may execute formulas embedded in IDs or provider names.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _money(result, model):
    cost = result.get("cost")
    if type(cost) not in (float, int) or not math.isfinite(cost) or cost < 0:
        cost = None
    tokens = result.get("input_tokens")
    if tokens is None:
        tokens = result.get("prompt_tokens")
    estimate = None
    if type(tokens) is int and tokens >= 0:
        # Plan's provisional input-only USD rates per million tokens.
        rate = Decimal("0.042" if model.startswith(("jev-", "microsoft/")) else "0.10")
        estimate = format(tokens * rate / 1_000_000, "f")
    else:
        tokens = None
    return {"cost_usd": cost, "estimated_input_usd": estimate,
            "input_tokens": tokens, "total_tokens": result.get("total_tokens")}


def _decision(item, row, reason, limits):
    if reason:
        return "review", reason
    if row["review"]:
        return "review", row["review"]
    if not limits:
        return "unlocked", None
    if item == "G":
        return "pass", None
    if row["confidence"] >= limits[item]:
        return "automatic", None
    return "review", "low_confidence"


def export_analysis(db_path, output, bundle, *, split="dev", models=None, runs=None, reference=None):
    answers, count, jobs, lock = load_results(db_path, bundle, split, models, runs)
    refs = references(answers, bundle, reference) if reference else {}
    digest = bundle_hash(bundle)
    lock_id = lock["id"] if lock else ""
    rows = []
    for answer in answers:
        key = answer["answer_id"]
        for model, groups in jobs.items():
            limits = lock["settings"]["thresholds"][model] if lock else {}
            for run in range(1, count + 1):
                group = groups.get((key, run), {})
                gate = group.get("G", {})
                reason = answer["reason"]
                if limits and not reason:
                    reason = gate_reason(gate["review"], gate["p_yes"], limits["G"])
                gate_decision, _ = _decision("G", gate, reason, limits)
                for item in ("G", *ITEMS):
                    result = dict(group.get(item, {}))
                    decision, review = _decision(item, result, reason, limits)
                    rows.append({
                        "answer_id": key, "task": answer["task"], "split": split, "item": item,
                        "model_requested": model, "run": run, "bundle_hash": digest, "lock_id": lock_id,
                        "gate_level": gate["level"] if gate else None,
                        "gate_p_yes": gate["p_yes"] if gate else None,
                        "gate_threshold": limits.get("G"), "gate_decision": gate_decision, "gate_reason": reason,
                        "threshold": limits.get(item), "decision": decision, "review_reason": review,
                        "reference_level": refs.get(key, {}).get(item),
                        **{field: result.get(field) for field in (
                            "level", "confidence", "model_confidence", "p_yes", "probabilities",
                            "model_returned", "model_changed", "provider", "worker_version", "spec_hash",
                            "elapsed_ms", "finished_at")},
                        **_money(result, model),
                    })
    with output.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(rows[0])
        writer.writerows([_cell(v) for v in row.values()] for row in rows)
    return {"split": split, "answers": len(answers), "rows": len(rows), "models": list(jobs),
            "runs": count, "bundle_hash": digest, "lock_id": lock_id}
