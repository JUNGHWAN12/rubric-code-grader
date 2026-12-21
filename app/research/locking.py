"""Versioned validation settings. No credentials or research records in the lock."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tempfile

from app.answers.ingest import ITEMS, _unique_object
from app.config import bundle_hash, worker_spec
from app.judges.client import MODELS

LOCK_PATH = Path("locks/v1.1.json")


def _check(settings):
    if not isinstance(settings, dict) or set(settings) != {"bundle_hash", "spec_hash", "worker_version", "thresholds"}:
        raise ValueError("잠금 설정 항목을 확인하세요.")
    for key, length in (("bundle_hash", 64), ("spec_hash", 64), ("worker_version", 40)):
        if not isinstance(settings[key], str) or not re.fullmatch(r"[0-9a-f]{%d}" % length, settings[key]):
            raise ValueError(f"{key} 전체 해시를 확인하세요.")
    models = settings["thresholds"]
    if not isinstance(models, dict) or not models or not set(models) <= set(MODELS):
        raise ValueError("잠금에는 허용된 모델 ID가 필요합니다.")
    for values in models.values():
        if (not isinstance(values, dict) or set(values) != {"G", *ITEMS}
                or any(type(n) not in (float, int) or not 0 <= n <= 1 for n in values.values())):
            raise ValueError("모델별 G와 Q1~Q4 임계값을 모두 0~1로 지정하세요.")


def _read():
    try:
        text = LOCK_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        if LOCK_PATH.is_symlink():
            raise ValueError("잠금 파일의 연결이 끊겼습니다.") from None
        return []
    data = json.loads(text, object_pairs_hook=_unique_object)
    if (not isinstance(data, dict) or set(data) != {"version", "history"} or data["version"] != "v1.1"
            or not isinstance(data["history"], list) or not data["history"]):
        raise ValueError("잠금 파일 형식을 확인하세요.")
    previous = None
    for entry in data["history"]:
        if (not isinstance(entry, dict) or set(entry) != {"at", "reason", "settings", "previous", "id"}
                or entry["previous"] != previous
                or entry["id"] != bundle_hash({k: v for k, v in entry.items() if k != "id"})):
            raise ValueError("잠금 이력이 변경되었습니다. 이전 파일을 복원하세요.")
        _check(entry["settings"])
        previous = entry["id"]
    return data["history"]


def freeze(bundle, threshold_path, worker_version, change=None):
    settings = {"bundle_hash": bundle_hash(bundle), "spec_hash": worker_spec(bundle)["spec_hash"],
                "worker_version": worker_version,
                "thresholds": json.loads(threshold_path.read_text(encoding="utf-8-sig"),
                                         object_pairs_hook=_unique_object)}
    _check(settings)
    history = _read()
    if history and history[-1]["settings"] == settings:
        return history[-1]
    if history and not (change and change.strip()):
        raise ValueError("기존 잠금을 변경하려면 --change에 변경 사유를 기록하세요.")
    entry = {"at": datetime.now(timezone.utc).isoformat(), "reason": (change or "").strip() or "최초 고정",
             "settings": settings, "previous": history[-1]["id"] if history else None}
    entry["id"] = bundle_hash(entry)
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOCK_PATH.parent) as folder:
        tmp = Path(folder) / "lock.json"
        tmp.write_text(json.dumps({"version": "v1.1", "history": [*history, entry]},
                                  ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if _read() != history:
            raise ValueError("저장 중 잠금이 변경되었습니다.")
        tmp.replace(LOCK_PATH)
    return entry


def active_lock(bundle, split):
    if split not in ("dev", "validation"):
        raise ValueError("자료 분리를 확인하세요.")
    history = _read()
    if not history:
        if split == "validation":
            raise ValueError("검증용 자료는 v1.1 잠금 이후에만 사용할 수 있습니다.")
        return None
    entry = history[-1]
    settings = entry["settings"]
    if (settings["bundle_hash"] != bundle_hash(bundle)
            or settings["spec_hash"] != worker_spec(bundle)["spec_hash"]):
        raise ValueError("현재 설정이 v1.1 잠금과 다릅니다.")
    return entry


def select_models(models, lock):
    allowed = tuple(lock["settings"]["thresholds"]) if lock else MODELS
    selected = allowed if models is None else tuple(models)
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= set(allowed):
        raise ValueError("허용된 모델을 잠금 범위 안에서 중복 없이 선택하세요.")
    return selected


def gate_reason(review, p_yes, cutoff):
    if review:
        return "gate_" + review
    if type(p_yes) not in (int, float) or not 0 <= p_yes <= 1:
        raise ValueError("관문 확률을 확인하세요.")
    return "out_of_scope" if p_yes >= cutoff else None
