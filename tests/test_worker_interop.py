"""Optional local HTTPS contract and hard-stop test with the real JS Worker."""

import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from app.answers import import_answers
from app.config import load_bundle

ROOT = Path(__file__).resolve().parents[1]

# Only accelerate pacing in this subprocess. Use the normal parser, storage and transport.
ENTRY = """
from types import SimpleNamespace
from app.__main__ import main
from app.judges import batch
batch.time = SimpleNamespace(monotonic=batch.time.monotonic, sleep=lambda seconds: None)
main()
"""


def wait_file(path, process):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if path.exists():
            return
        if process.poll() is not None:
            raise RuntimeError(f"Test process exited early ({process.returncode})")
        time.sleep(0.05)
    raise TimeoutError(path.name)


@unittest.skipUnless(os.getenv("RUN_WORKER_TESTS") == "1", "Local Worker integration")
class WorkerIntegration(unittest.TestCase):
    def test_process_recovery_and_raw_reconstruction(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        database = folder / "demo.sqlite3"
        import_answers(database, ROOT / "examples/answers.jsonl", load_bundle(ROOT), split_seed=20261212)
        cert = folder / "cert.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-keyout", folder / "key.pem", "-out", cert, "-subj", "/CN=127.0.0.1",
                        "-addext", "subjectAltName=IP:127.0.0.1"], check=True, stderr=subprocess.PIPE)
        env = dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
                   GRADER_BATCH_TOKEN=secrets.token_hex(32), SSL_CERT_FILE=str(cert))
        command = [sys.executable, "-c", ENTRY, "judge", "run", "--split", "dev",
                   "--runs", "3", "--db", str(database)]

        def run(*options):
            result = subprocess.run([*command, *options], cwd=ROOT, env=env, capture_output=True,
                                    check=True, timeout=60)
            return json.loads(result.stdout)

        with subprocess.Popen(["node", "tests/fixtures/mock-worker.mjs", folder], cwd=ROOT, env=env) as server:
            try:
                wait_file(folder / "port", server)
                port = int((folder / "port").read_text())
                env["GRADER_WORKER_URL"] = f"https://127.0.0.1:{port}"
                self.assertEqual(run("--dry-run")["planned"], 240)
                with subprocess.Popen(command, cwd=ROOT, env=env, stderr=subprocess.DEVNULL) as client:
                    try:
                        wait_file(folder / "inflight", client)
                    finally:
                        client.kill()
                report = run()
                self.assertEqual((report["reused"], report["finished"]), (37, 203))
                self.assertEqual(run()["attempts"], 0)
            finally:
                server.terminate()

        db = sqlite3.connect(database)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM judge_attempts WHERE state='interrupted'").fetchone()[0], 1)
        rows = db.execute("SELECT answer_id,item,model,run,response,level,confidence FROM judgments").fetchall()
        self.assertEqual(len(rows), 240)
        self.assertEqual(len({r[:4] for r in rows}), 240)
        for _, item, model, _, response, level, confidence in rows:
            raw = json.loads(response)["raw_response"]
            self.assertEqual(raw["model"], model)
            answers = raw["answers"]
            answer = answers[0] if isinstance(answers, list) else answers[item]
            if item in ("G", "Q4"):
                p = answer.get("probability", answer.get("noul"))
                self.assertEqual(level, "예" if p > 0.5 else "아니오")
                self.assertAlmostEqual(confidence, max(p, 1-p))
            else:
                dist = answer["probabilities"]
                probs = [p["probability"] for p in dist] if isinstance(dist, list) else list(dist.values())
                self.assertEqual(level, str(probs.index(max(probs))))
                self.assertAlmostEqual(confidence, max(probs))
        self.assertNotIn(env["GRADER_BATCH_TOKEN"], "\n".join(db.iterdump()))
