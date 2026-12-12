"""Read the research configuration and identify the exact settings used to grade."""

import hashlib
import json
from pathlib import Path

import yaml


class _ConfigLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if type(key) is int:
                key = str(key)  # Numeric rubric levels are JSON object keys.
            if not isinstance(key, str):
                raise ValueError(f"설정 키는 문자열 또는 정수여야 합니다 (행 {key_node.start_mark.line + 1}).")
            if key in mapping:
                raise ValueError(f"중복 설정 키 {key!r} (행 {key_node.start_mark.line + 1})")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def _load_mapping(path: Path) -> dict:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_ConfigLoader)
        if not isinstance(data, dict) or not data:
            raise ValueError("비어 있지 않은 설정 맵이 필요합니다.")
        # YAML also admits dates and non-finite floats, which cannot identify a JSON spec.
        json.dumps(data, allow_nan=False)
    except (yaml.YAMLError, TypeError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error
    return data


def load_bundle(root: Path) -> dict:
    """Read four task cards, the rubric and the question spec under root/config."""
    config = root / "config"
    return {
        "tasks": {task: _load_mapping(config / "tasks" / f"{task}.yaml")
                  for task in ("T1", "T2", "T3", "T4")},
        "rubric": _load_mapping(config / "rubric.yaml"),
        "question_spec": _load_mapping(config / "question_spec.yaml"),
    }


def bundle_hash(bundle: dict) -> str:
    """Hash canonical UTF-8 JSON. Rubric level and test case order is significant."""
    canonical = json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def spec_hash(spec: dict) -> str:
    """The embedded digest is not part of its own input."""
    return bundle_hash({key: value for key, value in spec.items() if key != "spec_hash"})


def worker_spec(bundle: dict) -> dict:
    """Only package the prompt fields used by the Worker."""
    spec = {
        "version": bundle["question_spec"]["version"],
        "questions": bundle["question_spec"]["questions"],
        "tasks": {
            key: {"description": card["description"], "steps": card["steps"]}
            for key, card in bundle["tasks"].items()
        },
    }
    spec["spec_hash"] = spec_hash(spec)
    return spec
