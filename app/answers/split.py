"""Reproducible stratified allocation and aggregate design checks."""

from collections import Counter, defaultdict
from hashlib import sha256
import json

from .ingest import ITEMS

MIN_PER_LEVEL = 15


def _development_ids(rows, seed):
    """Allocate 30% by largest remainder, breaking ties independently of input order."""
    groups = defaultdict(list)
    for row in rows:
        key = (row["task"], row["author_code"], row["out_of_scope"])
        groups[key].append(row["answer_id"])

    def rank(value):
        data = json.dumps([seed, value], ensure_ascii=False, separators=(",", ":"))
        return sha256(data.encode()).digest()

    target = (3 * len(rows) + 5) // 10
    quotas = {key: divmod(3 * len(ids), 10) for key, ids in groups.items()}
    remaining = target - sum(base for base, _ in quotas.values())
    order = sorted(groups, key=lambda key: (-quotas[key][1], rank(key)))
    dev = set()
    for i, key in enumerate(order):
        take = quotas[key][0] + (i < remaining)
        dev.update(sorted(groups[key], key=rank)[:take])
    return dev


def _coverage(validation, bundle):
    # Overall design levels can be free text. They are not item-level scores.
    intended = Counter(row["intended_level"] for row in validation if not row["out_of_scope"])
    counts = {item: dict.fromkeys(bundle["rubric"][item]["levels"], 0) for item in ITEMS}
    missing = Counter()
    for row in validation:
        if row["out_of_scope"]:
            continue
        scores = json.loads(row["intended_scores"])
        for item, levels in counts.items():
            if item not in scores:
                missing[item] += 1
            elif scores[item] not in levels:
                raise ValueError(f"등록된 {item} 단계와 현재 루브릭이 다릅니다.")
            else:
                levels[scores[item]] += 1
    shortfalls = {}
    for item, levels in counts.items():
        gaps = {k: MIN_PER_LEVEL - n for k, n in levels.items() if n < MIN_PER_LEVEL}
        if gaps:
            shortfalls[item] = gaps
    return {
        "validation_intended_levels": dict(sorted(intended.items())),
        "validation_levels": counts, "missing_levels": dict(missing),
        "minimum_per_level": MIN_PER_LEVEL, "shortfalls": shortfalls,
        "coverage_met": not shortfalls,
    }


def partition(db, seed: int, bundle: dict, *, preview: bool = False) -> dict:
    """Freeze membership and its summary together. A retry returns the saved summary."""
    saved = db.execute("SELECT seed, summary FROM answer_split").fetchone()
    if saved:
        if saved["seed"] != str(seed):
            raise ValueError(f"이미 시드 {saved['seed']}로 분리가 고정되었습니다.")
        return json.loads(saved["summary"])

    rows = db.execute("""
        SELECT answer_id, task, author_code, out_of_scope, intended_level, intended_scores FROM answers
    """).fetchall()
    if not rows:
        raise ValueError("먼저 가상 답안을 등록하세요.")
    dev = _development_ids(rows, seed)
    validation = [row for row in rows if row["answer_id"] not in dev]
    summary = {
        "seed": seed, "frozen": not preview, "total": len(rows),
        "dev": len(dev), "validation": len(validation),
        "out_of_scope": sum(row["out_of_scope"] for row in rows),
        "validation_out_of_scope": sum(row["out_of_scope"] for row in validation),
        **_coverage(validation, bundle),
    }
    if not preview:
        db.executemany("UPDATE answers SET split = ? WHERE answer_id = ?",
                       (("dev" if row["answer_id"] in dev else "validation", row["answer_id"])
                        for row in rows))
        db.execute("INSERT INTO answer_split(id, seed, summary) VALUES (1, ?, ?)",
                   (str(seed), json.dumps(summary, ensure_ascii=False)))
    return summary
