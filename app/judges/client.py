"""Send one rubric question to the configured Worker without logging credentials."""

from dataclasses import dataclass
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.config import load_bundle, spec_hash, worker_spec
from app.grading.preprocess import preprocess

MODELS = ("jev-1.13.0", "gpt-6-luna", "microsoft/microsoft-decision-1.1-20261117",
          "google/gemini-decision-1-20261111")


class WorkerError(RuntimeError):
    """Only locally defined error names may reach logs and reports."""

    def __init__(self, name, status=None, response=None):
        super().__init__(name)
        self.status = status
        self.response = response


@dataclass(frozen=True)
class Judgment:
    response: dict
    level: str | None
    confidence: float | None
    review: str | None = None

    @property
    def model_changed(self):
        returned = self.response.get("model_returned")
        return returned is not None and returned != self.response["model_requested"]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _contains_credentials(value, token):
    if isinstance(value, str):
        return token in value
    if isinstance(value, list):
        return any(_contains_credentials(v, token) for v in value)
    if isinstance(value, dict):
        for key, field in value.items():
            if token in key or _contains_credentials(field, token):
                return True
            if (key.lower().replace("-", "_") in {"authorization", "api_key", "apikey"}
                    and field != "[redacted]"):
                return True
    return False


def _decode(data, question):
    if (not isinstance(data.get("model_returned"), str) or not data["model_returned"].strip()
            or not isinstance(data.get("raw_response"), dict)
            or not {"provider", "usage", "model_confidence"} <= data.keys()):
        raise WorkerError("invalid_response", 200)
    if question["type"] == "noul":
        yes = data.get("p_yes")
        if not _probability(yes):
            raise WorkerError("invalid_probability", 200)
        probabilities = [1 - yes, yes]
        levels = ["아니오", "예"]
    else:
        probabilities = data.get("probabilities")
        levels = [str(i) for i in range(len(question["criteria"]))]
        if (not isinstance(probabilities, list) or len(probabilities) != len(levels)
                or not all(map(_probability, probabilities))
                or not math.isclose(sum(probabilities), 1, abs_tol=1e-6)):
            raise WorkerError("invalid_probability", 200)
    confidence = max(probabilities)
    if not _probability(data.get("confidence")) or not math.isclose(data["confidence"], confidence, abs_tol=1e-6):
        raise WorkerError("invalid_confidence", 200)
    if probabilities.count(confidence) > 1:
        return Judgment(data, None, confidence, "tie")
    return Judgment(data, levels[probabilities.index(confidence)], confidence)


class WorkerClient:
    def __init__(self, bundle):
        base = os.getenv("GRADER_WORKER_URL", "").strip()
        parts = urlsplit(base)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment or parts.path not in ("", "/")):
            raise ValueError("GRADER_WORKER_URL에 Worker의 HTTPS 기본 주소를 설정하세요.")
        self.url = base.rstrip("/") + "/v1/judge"
        self._token = os.getenv("GRADER_BATCH_TOKEN", "")
        if not self._token or not self._token.isascii() or not self._token.isprintable() or " " in self._token:
            raise ValueError("GRADER_BATCH_TOKEN 환경 변수를 확인하세요.")
        self.spec = worker_spec(bundle)
        self.digest = spec_hash(self.spec)
        self.version = None
        self._http = build_opener(_NoRedirect)

    def _post(self, body, *, manifest=False):
        url = self.url.removesuffix("judge") + "manifest" if manifest else self.url
        request = Request(url, data=json.dumps(body, ensure_ascii=False).encode(),
                          headers={"User-Agent": "RubricGrader/0.1", "Content-Type": "application/json"})
        request.add_unredirected_header("Authorization", "Bearer " + self._token)
        try:
            try:
                response = self._http.open(request, timeout=25)
            except HTTPError as exc:
                response = exc
            with response:
                status = response.code
                raw = response.read(4 * 1024 * 1024 + 1)
        except (OSError, HTTPException, ValueError):
            raise WorkerError("connection_error") from None
        if status == 409:
            raise WorkerError("lock_mismatch" if self.version else "spec_mismatch", status)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or len(raw) > 4 * 1024 * 1024:
                raise ValueError
            if _contains_credentials(data, self._token):
                raise WorkerError("unsafe_response", status)
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        except (ValueError, RecursionError):
            raise WorkerError("http_error" if status != 200 else "invalid_response", status) from None
        if "spec_hash" in data and data["spec_hash"] != self.digest:
            raise WorkerError("spec_mismatch", status)
        if status not in (200, 422, 502):
            name = {400: "bad_request", 401: "bad_token", 413: "too_large",
                    429: "rate_limited", 503: "not_configured"}.get(status, "http_error")
            raise WorkerError(name, status)
        if status == 502 and "spec_hash" not in data:
            raise WorkerError("provider_error", 502)
        if data.get("spec_hash") != self.digest:
            raise WorkerError("spec_mismatch", status)
        return status, data

    def verify(self, version, models):
        status, data = self._post({}, manifest=True)
        if (status != 200 or data.get("worker_version") != version
                or not isinstance(data.get("models"), list)
                or any(model not in data["models"] for model in models)):
            raise WorkerError("lock_mismatch", status)
        self.version = version

    def judge(self, item, model, task, code, explanation) -> Judgment:
        question = self.spec["questions"].get(item)
        if not question or model not in MODELS or task not in self.spec["tasks"]:
            raise ValueError("허용된 항목, 모델, 과제를 확인하세요.")
        if len(code.encode()) + len(explanation.encode()) > 16384:
            raise WorkerError("too_large")
        body = {"item": item, "model": model, "task": task, "spec_hash": self.digest,
                "code": code, "explanation": explanation}
        if self.version:
            body["worker_version"] = self.version
        status, data = self._post(body)
        if self.version and data.get("worker_version") != self.version:
            raise WorkerError("lock_mismatch", status)
        if self.version and status == 200 and data.get("model_returned") != model:
            raise WorkerError("model_mismatch", status, data)
        if (data.get("item") != item or data.get("model_requested") != model
                or data.get("type") != question["type"] or not data.get("worker_version")
                or not isinstance(data.get("request_body"), dict) or "raw_response" not in data
                or type(data.get("elapsed_ms")) is not int or data["elapsed_ms"] < 0):
            raise WorkerError("invalid_response", status)
        if status == 502:
            raise WorkerError("provider_error", status, data)
        if status == 422 and data.get("error") == "refusal":
            return Judgment(data, None, None, "refusal")
        if status != 200 or "error" in data:
            raise WorkerError("invalid_response", status)
        return _decode(data, question)


def judge(item, model, task, code, explanation) -> Judgment:
    """Preprocess one synthetic answer before sending it to the Worker."""
    bundle = load_bundle(Path.cwd())
    if task not in bundle["tasks"]:
        raise ValueError("과제 번호를 확인하세요.")
    checked = preprocess(task, code, explanation, tasks=bundle["tasks"])
    if checked.cleaned_code is None or checked.privacy_flags:
        raise ValueError("문법 오류 또는 개인정보 의심으로 전송할 수 없습니다.")
    return WorkerClient(bundle).judge(item, model, task, checked.cleaned_code, explanation)
