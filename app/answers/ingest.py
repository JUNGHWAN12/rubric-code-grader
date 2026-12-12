"""CSV and JSONL input for one local research dataset."""

import csv
import json

from app.config import bundle_hash
from app.db import save_bundle
from app.grading.preprocess import preprocess

FIELDS = ("answer_id", "task", "author_code", "intended_level", "error_type",
          "out_of_scope", "code", "explanation")
ITEMS = ("Q1", "Q2", "Q3", "Q4")


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("중복된 JSON 키가 있습니다.")
    return result


def read_records(path):
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".jsonl"):
        raise ValueError("CSV 또는 JSONL 파일을 지정하세요.")
    with path.open(encoding="utf-8-sig", newline="") as file:
        if suffix == ".csv":
            reader = csv.DictReader(file, strict=True)
            try:
                headers = reader.fieldnames
                if not headers or len(set(headers)) != len(headers):
                    raise ValueError("CSV 헤더가 없거나 열 이름이 중복됩니다.")
                for row in reader:
                    if None in row or None in row.values():
                        raise ValueError(f"{reader.line_num}행의 열 수가 일치하지 않습니다.")
                    yield reader.line_num, row
            except csv.Error as error:
                raise ValueError(f"{reader.line_num}행 부근의 CSV 형식을 확인하세요.") from error
        else:
            for line, text in enumerate(file, 1):
                if not text.strip():
                    continue
                try:
                    row = json.loads(text, object_pairs_hook=_unique_object)
                except (ValueError, RecursionError) as error:
                    raise ValueError(f"{line}행의 JSON 형식과 중복 키를 확인하세요.") from error
                yield line, row


def normalize_answer(row, bundle):
    if not isinstance(row, dict) or not set(FIELDS) <= row.keys() <= set(FIELDS + ITEMS):
        raise ValueError("필수 열이 없거나 알 수 없는 열이 있습니다.")
    answer = {}
    for field in FIELDS:
        value = row[field]
        if field == "out_of_scope":
            flag = str(value).strip().lower()
            if flag not in ("true", "false", "1", "0", "예", "아니오"):
                raise ValueError("out_of_scope에 true 또는 false를 입력하세요.")
            answer[field] = flag in ("true", "1", "예")
            continue
        if field in ("answer_id", "intended_level") and type(value) is int:
            value = str(value)
        if not isinstance(value, str) or "\x00" in value:
            raise ValueError(f"{field} 열의 문자열을 확인하세요.")
        if field not in ("code", "explanation"):
            value = value.strip()
        if not value.strip() and field not in ("explanation", "error_type"):
            raise ValueError(f"{field} 열이 비었습니다.")
        answer[field] = value

    if answer["task"] not in bundle["tasks"]:
        raise ValueError("등록되지 않은 과제입니다.")
    scores = {}
    for item in ITEMS:
        value = row.get(item)
        if value is None or value == "":
            continue
        level = str(value).strip()
        if level not in bundle["rubric"][item]["levels"]:
            raise ValueError(f"{item}의 의도 단계가 루브릭과 맞지 않습니다.")
        scores[item] = level
    answer["intended_scores"] = json.dumps(scores, ensure_ascii=False)
    return answer


def ingest_file(db, path, bundle: dict) -> dict:
    """Import a whole file or nothing. Never overwrite a previously registered answer."""
    added = duplicates = 0
    digest = bundle_hash(bundle)
    check_only = db.execute("SELECT kind FROM dataset WHERE id=1").fetchone()[0] == "check"
    frozen = db.execute("SELECT 1 FROM answer_split").fetchone() is not None
    for line, row in read_records(path):
        try:
            answer = normalize_answer(row, bundle)
            is_fixture = answer["author_code"] == "AI" and answer["intended_level"] == "점검용"
            if is_fixture != check_only:
                raise ValueError("자료와 DB의 용도가 다릅니다. 점검용 자료는 check import로만 등록하세요.")
            fingerprint = bundle_hash(answer)
        except ValueError as error:
            raise ValueError(f"{line}행 입력 오류 — {error}") from error
        existing = db.execute("SELECT source_hash FROM answers WHERE answer_id = ?",
                              (answer["answer_id"],)).fetchone()
        if existing:
            if existing["source_hash"] != fingerprint:
                raise ValueError(f"{line}행의 답안 번호가 다른 내용으로 이미 등록되었습니다.")
            duplicates += 1
            continue
        if frozen:
            raise ValueError(f"{line}행을 추가할 수 없습니다. 이미 분리가 고정된 자료입니다.")
        checked = preprocess(answer["task"], answer["code"], answer["explanation"],
                             tasks=bundle["tasks"])
        if checked.privacy_flags:
            raise ValueError(f"{line}행 설명문에 개인정보 의심 패턴이 있습니다. 원본을 확인하세요.")
        if not added:
            save_bundle(db, digest, bundle)
        db.execute("""
            INSERT INTO answers (
                answer_id, task, author_code, intended_level, error_type, out_of_scope,
                code, explanation, intended_scores, cleaned_code, syntax_error_line,
                forbidden_calls, bundle_hash, source_hash
            ) VALUES (
                :answer_id, :task, :author_code, :intended_level, :error_type, :out_of_scope,
                :code, :explanation, :intended_scores, :cleaned_code, :syntax_error_line,
                :forbidden_calls, :bundle_hash, :source_hash
            )
        """, dict(answer, cleaned_code=checked.cleaned_code, syntax_error_line=checked.syntax_error_line,
                  forbidden_calls=json.dumps(checked.forbidden_calls, ensure_ascii=False),
                  bundle_hash=digest, source_hash=fingerprint))
        added += 1
    if not added and not duplicates:
        raise ValueError("등록할 답안이 없습니다.")
    total = db.execute("SELECT count(*) FROM answers").fetchone()[0]
    return {"inserted": added, "duplicates": duplicates, "total": total, "frozen": frozen}
