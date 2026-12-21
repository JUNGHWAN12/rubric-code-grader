"""Read a complete, consistent snapshot for analysis without loading answer text."""

from collections import defaultdict
from contextlib import closing
import json
import sqlite3

from app.answers.ingest import ITEMS, read_records
from app.config import bundle_hash, worker_spec
from app.research.locking import active_lock, gate_reason, select_models


def references(answers, bundle, path):
    if path is None:
        return {row["answer_id"]: {"G": "예" if row["out_of_scope"] else "아니오",
                                   **json.loads(row["intended_scores"])} for row in answers}
    ids = {row["answer_id"] for row in answers}
    labels = {}
    for line, row in read_records(path):
        if not isinstance(row, dict) or set(row) != {"answer_id", "G", *ITEMS}:
            raise ValueError(f"기준 점수 {line}행의 열을 확인하세요.")
        key = row["answer_id"]
        if not isinstance(key, str) or key not in ids or key in labels:
            raise ValueError(f"기준 점수 {line}행에 다른 자료의 번호 또는 중복이 있습니다.")
        if row["G"] not in ("예", "아니오"):
            raise ValueError(f"기준 점수 {line}행의 G는 예 또는 아니오로 입력하세요.")
        labels[key] = {"G": row["G"]}
        for item in ITEMS:
            if row[item] in ("", None):
                continue
            level = str(row[item])
            if level not in bundle["rubric"][item]["levels"]:
                raise ValueError(f"기준 점수 {line}행의 {item} 단계를 확인하세요.")
            labels[key][item] = level
    if labels.keys() != ids:
        raise ValueError("선택한 자료 전체에 대한 기준 점수가 필요합니다.")
    return labels


def probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _check(row, spec, bundle, lock):
    item = row["item"]
    if row["spec_hash"] != spec or item not in ("G", *ITEMS):
        raise ValueError("현재 명세와 저장된 판정이 다릅니다.")
    if lock and (row["worker_version"] != lock["settings"]["worker_version"]
                 or row["model_changed"] or row["model_requested"] != row["model"]
                 or (row["review"] != "refusal" and row["model_returned"] != row["model"])):
        raise ValueError("잠금과 저장된 판정이 다릅니다.")
    valid = ("예", "아니오") if item == "G" else bundle["rubric"][item]["levels"]
    if row["review"] not in (None, "refusal", "tie") or (
        row["review"] is None and (row["level"] not in valid or not probability(row["confidence"])
                                   or (item == "G" and not probability(row["p_yes"])))):
        raise ValueError("저장된 단계와 확률을 확인하세요.")


def load_results(path, bundle, split, models, runs):
    lock = active_lock(bundle, split)
    lock_id = lock["id"] if lock else ""
    digest = bundle_hash(bundle)
    spec = worker_spec(bundle)["spec_hash"]
    if not path.is_file():
        raise ValueError("연구용 DB 경로를 확인하세요.")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        dataset = db.execute("SELECT kind FROM dataset WHERE id=1").fetchone()
        if not dataset or dataset["kind"] != "research":
            raise ValueError("점검용 DB는 연구 분석에 사용할 수 없습니다.")
        answers = db.execute("""
            SELECT a.answer_id, a.task, a.intended_scores, a.out_of_scope, r.reason
            FROM answers a LEFT JOIN judge_reviews r
              ON a.answer_id=r.answer_id AND r.bundle_hash=?
            WHERE a.split=? AND EXISTS (SELECT 1 FROM answer_split)
            ORDER BY a.answer_id
        """, (digest, split)).fetchall()
        if not answers:
            raise ValueError("먼저 답안 분리를 고정하세요.")
        # Databases created before locks existed contain only unlocked runs.
        scoped = "lock_id" in {r["name"] for r in db.execute("PRAGMA table_info(judge_attempts)")}
        scope = "j.lock_id=?" if scoped else "?=''"
        params = (split, digest, lock_id)
        available = dict(db.execute(f"""
            SELECT j.model, MAX(j.run) FROM judge_attempts j JOIN answers a USING(answer_id)
            WHERE a.split=? AND j.bundle_hash=? AND {scope} GROUP BY j.model
        """, params))
        if not available and all(a["reason"] for a in answers) and runs is not None and (models or lock):
            selected = select_models(models, lock)
            if type(runs) is not int or runs < 1:
                raise ValueError("분석할 회차 수를 확인하세요.")
            return answers, runs, {model: {} for model in selected}, lock
        if not available:
            raise ValueError("현재 설정의 판정이 없습니다. judge run을 확인하세요.")
        selected = select_models(sorted(available) if models is None else models, lock)
        if not set(selected) <= set(available):
            raise ValueError("선택한 모델의 판정이 없습니다.")
        count = max(available[m] for m in selected) if runs is None else runs
        if type(count) is not int or not 1 <= count <= min(available[m] for m in selected):
            raise ValueError("분석할 회차 수와 완료된 판정을 확인하세요.")
        jobs = {model: defaultdict(dict) for model in selected}
        fields = ("p_yes", "spec_hash", "worker_version", "model_requested", "model_returned", "provider",
                  "elapsed_ms", "model_confidence", "probabilities", "usage.cost", "usage.input_tokens",
                  "usage.prompt_tokens", "usage.total_tokens")
        projection = ", ".join(f"json_extract(j.response,'$.{f}') AS {f.split('.')[-1]}" for f in fields)
        placeholders = ",".join("?" for _ in selected)
        for row in db.execute(f"""
            SELECT j.answer_id, j.model, j.run, j.item, j.level, j.confidence, j.review,
                   j.model_changed, j.finished_at, {projection}
            FROM judgments j JOIN answers a USING(answer_id)
            WHERE a.split=? AND j.bundle_hash=? AND {scope} AND j.run<=? AND j.model IN ({placeholders})
        """, (*params, count, *selected)):
            _check(row, spec, bundle, lock)
            jobs[row["model"]][row["answer_id"], row["run"]][row["item"]] = row

    eligible = {a["answer_id"] for a in answers if a["reason"] is None}
    for model, groups in jobs.items():
        if len(groups) != len(eligible) * count:
            raise ValueError("완료되지 않은 판정이 있습니다. judge run을 재개하거나 --runs를 확인하세요.")
        for (key, _), pred in groups.items():
            if key not in eligible or "G" not in pred:
                raise ValueError("관문 판정이 없거나 답안 상태가 다릅니다.")
            expected = {"G", *ITEMS}
            if split == "validation" and gate_reason(pred["G"]["review"], pred["G"]["p_yes"],
                                                     lock["settings"]["thresholds"][model]["G"]):
                expected = {"G"}
            if set(pred) != expected:
                raise ValueError("완료되지 않은 판정 또는 관문 조건과 다른 판정이 있습니다.")
    return answers, count, jobs, lock
