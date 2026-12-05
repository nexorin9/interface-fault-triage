"""任务 23：四配置项来自环境变量；缺项可读；超时生效且是协议错误。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from fault_triage import config
from fault_triage.model_gateway import ModelGateway, ModelProtocolError

SCHEMA = {
    "type": "object",
    "required": ["verdict"],
    "properties": {"verdict": {"type": "string"}},
}
MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.fixture(autouse=True)
def _clean_model_env(monkeypatch):
    for name in (
        "MODEL_BASE_URL", "MODEL_API_KEY", "MODEL_NAME", "MODEL_TIMEOUT_SECONDS"
    ):
        monkeypatch.delenv(name, raising=False)
    yield


def test_missing_api_key_names_variable_and_command(monkeypatch):
    monkeypatch.setenv("MODEL_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("MODEL_NAME", "local-model")
    with pytest.raises(config.ConfigError) as exc:
        ModelGateway()
    msg = str(exc.value)
    assert "MODEL_API_KEY" in msg
    assert "merge-semantic" in msg
    assert exc.value.missing == ["MODEL_API_KEY"]


def test_missing_config_exit_code_nonzero():
    env = os.environ.copy()
    for name in ("MODEL_BASE_URL", "MODEL_API_KEY", "MODEL_NAME"):
        env.pop(name, None)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "from fault_triage.model_gateway import ModelGateway; "
        "ModelGateway().complete_json([], {})"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env
    )
    assert proc.returncode != 0
    assert "MODEL_API_KEY" in proc.stderr


def test_timeout_config_enforced_with_slow_stub(monkeypatch, tmp_path):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            calls.append(self.path)
            time.sleep(0.6)
            raw = b'{"choices":[],"usage":{}}'
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception:
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv(
            "MODEL_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}/v1"
        )
        monkeypatch.setenv("MODEL_API_KEY", "test-model-key")
        monkeypatch.setenv("MODEL_NAME", "local-model")
        monkeypatch.setenv("MODEL_TIMEOUT_SECONDS", "0.15")
        audit = tmp_path / "calls.jsonl"
        gateway = ModelGateway(max_attempts=1, audit_path=audit)
        with pytest.raises(ModelProtocolError) as exc:
            gateway.complete_json(MESSAGES, SCHEMA)
        gateway.close()

        assert "模型服务不可达" in str(exc.value)
        assert "退回确定性归并" in str(exc.value)
        assert len(calls) == 1
        meta = json.loads(audit.read_text(encoding="utf-8").splitlines()[0])
        assert meta["verdict"] == "timeout"
        assert meta["latency_ms"] < 600
    finally:
        server.shutdown()
        server.server_close()
