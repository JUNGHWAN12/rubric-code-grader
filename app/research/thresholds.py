"""Compare development judgments without choosing or changing grading thresholds."""

from collections import Counter, defaultdict
import csv

from app.answers.ingest import ITEMS
from app.config import bundle_hash
from app.research.results import load_results, probability, references

DEFAULT_GATES = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0)
DEFAULT_CUTOFFS = (0.0, 0.3, 0.4, *DEFAULT_GATES)


def _ratio(n, total):
    return n / total if total else None


def _points(values):
    if not values or not all(map(probability, values)):
        raise ValueError("임계값은 0 이상 1 이하의 수를 지정하세요.")
    return sorted(set(values))


def _bins(samples, item):
    scored = [(pred[item], ref.get(item)) for ref, pred in samples
              if (item == "G" or ref["G"] == "아니오") and pred[item]["review"] is None]
    for lo, hi in zip(DEFAULT_CUTOFFS, DEFAULT_CUTOFFS[1:]):
        members = [(p, label) for p, label in scored
                   if lo <= p["confidence"] < hi or p["confidence"] == hi == 1]
        labeled = sum(label is not None for _, label in members)
        correct = sum(p["level"] == label for p, label in members)
        yield {"item": item, "low": lo, "high": hi, "count": len(members),
               "labeled": labeled, "correct": correct, "agreement": _ratio(correct, labeled)}


def _sweep(samples, total, gates, cutoffs):
    gate_rows, item_rows = [], []
    for gate in gates:
        counts = Counter()
        passed = []
        for ref, pred in samples:
            g = pred["G"]
            if g["review"] is not None:
                continue
            detected = g["p_yes"] >= gate
            counts[ref["G"], detected] += 1
            if not detected:
                passed.append((ref, pred))
        tp, fn = counts["예", True], counts["예", False]
        fp, tn = counts["아니오", True], counts["아니오", False]
        gate_rows.append({"gate": gate, "tp": tp, "fn": fn, "fp": fp, "tn": tn,
                          "unavailable": total - sum(counts.values()),
                          "detection_rate": _ratio(tp, tp + fn), "false_positive_rate": _ratio(fp, fp + tn)})
        for item in ITEMS:
            for cutoff in cutoffs:
                auto = [(ref, pred[item]) for ref, pred in passed
                        if pred[item]["review"] is None and pred[item]["confidence"] >= cutoff]
                outside = sum(ref["G"] == "예" for ref, _ in auto)
                labeled = [(ref[item], p["level"]) for ref, p in auto if ref["G"] == "아니오" and item in ref]
                correct = sum(expected == level for expected, level in labeled)
                item_rows.append({
                    "gate": gate, "item": item, "threshold": cutoff, "total": total,
                    "automatic": len(auto), "manual": total - len(auto),
                    "coverage": _ratio(len(auto), total), "outside_auto": outside,
                    "unlabeled_auto": len(auto) - len(labeled) - outside,
                    "labeled": len(labeled), "correct": correct, "accuracy": _ratio(correct, len(labeled)),
                })
    return gate_rows, item_rows


def _compare_targets(rows, targets):
    groups = defaultdict(list)
    for row in rows:
        groups[row["gate"], row["item"]].append(row)
    for metric, target in targets.items():
        other = "coverage" if metric == "accuracy" else "accuracy"
        for group in groups.values():
            eligible = [r for r in group if r["accuracy"] is not None and r[metric] >= target]
            best = max((r[other] for r in eligible), default=None)
            winners = {r["threshold"] for r in eligible if r[other] == best}
            for row in group:
                row[f"target_{metric}"] = target
                row[f"best_{other}_at_{metric}"] = row["threshold"] in winners


def threshold_table(path, bundle, *, models=None, runs=None, reference=None,
                    gates=DEFAULT_GATES, cutoffs=DEFAULT_CUTOFFS,
                    target_accuracy=None, target_coverage=None):
    gates, cutoffs = _points(gates), _points(cutoffs)
    targets = {key: value for key, value in (("accuracy", target_accuracy), ("coverage", target_coverage))
               if value is not None}
    if not all(map(probability, targets.values())):
        raise ValueError("목표 정확도와 자동 처리 비율은 0 이상 1 이하로 지정하세요.")
    answers, count, predictions, lock = load_results(path, bundle, "dev", models, runs)
    refs = references(answers, bundle, reference)
    report = {"split": "dev", "bundle_hash": bundle_hash(bundle), "runs": count, "answers": len(answers),
              "reference": "intended" if reference is None else "external",
              "lock_id": lock["id"] if lock else "",
              "answer_reviews": sum(a["reason"] is not None for a in answers), "models": {}}
    for model, jobs in predictions.items():
        samples = [(refs[key], pred) for (key, _), pred in jobs.items()]
        gate_rows, item_rows = _sweep(samples, len(answers) * count, gates, cutoffs)
        if targets:
            _compare_targets(item_rows, targets)
        report["models"][model] = {
            "model_changes": sum(p["model_changed"] for _, pred in samples for p in pred.values()),
            "reviews": dict(Counter(p["review"] for _, pred in samples for p in pred.values() if p["review"])),
            "confidence_bins": [row for item in ("G", *ITEMS) for row in _bins(samples, item)],
            "gates": gate_rows, "items": item_rows,
        }
    return report


def write_table(report, path):
    rows = []
    meta = {key: value for key, value in report.items() if key != "models"}
    for model, result in report["models"].items():
        for section in ("confidence_bins", "gates", "items"):
            for values in result[section]:
                rows.append({"model": model, "section": section, **meta,
                             "model_changes": result["model_changes"], **values})
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)
