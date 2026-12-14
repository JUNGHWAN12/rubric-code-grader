"""Build a local sandbox from the pinned base and run only its immutable image ID."""

import hashlib
from pathlib import Path
import re
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
CONTEXT = HERE / "image"
RECIPE = hashlib.sha256(b"\0".join(
    (CONTEXT / name).read_bytes() for name in ("Dockerfile", "sitecustomize.py", ".dockerignore")
)).hexdigest()
PIN = HERE.parents[1] / "data" / f"runner-{RECIPE}.iid"
SANDBOX = (HERE / "_sandbox.py").read_text(encoding="utf-8")


def _read_pin(path):
    image_id = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ValueError("Docker 이미지 ID가 잘못되었습니다. image build를 다시 실행하세요.")
    return image_id


def build_image():
    PIN.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=PIN.parent) as tmp:
        path = Path(tmp) / "image.id"
        result = subprocess.run(["docker", "build", "--load", "--network=none", "--pull=false",
                                 "--tag", f"rubric-code-grader-runner:{RECIPE}",
                                 "--iidfile", str(path), str(CONTEXT)])
        if result.returncode:
            raise RuntimeError("Docker 이미지 빌드 실패")
        image_id = _read_pin(path)
        path.replace(PIN)
    return {"image": image_id, "recipe": RECIPE}


# Snapshot once per invocation, so a concurrent rebuild cannot mix results.
try:
    IMAGE = _read_pin(PIN)
except (FileNotFoundError, ValueError):
    # Keep 'image build' available to replace a damaged or absent pin.
    IMAGE = None
RUNTIME = hashlib.sha256(b"\0".join([
    (IMAGE or RECIPE).encode(), SANDBOX.encode(), (HERE / "runner.py").read_bytes(),
])).hexdigest()
