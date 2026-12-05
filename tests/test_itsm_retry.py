"""任务 41：5xx 指数退避 ≤2 次；4xx 不重试；超次转 pending_writeback。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup
from fault_triage.outbound.itsm import ItSMClient


@pytest.fixture
def server():
    state: dict[str, Any] = {"status": 503, "calls": 0, "respond_after": 0, "lock": threading.Lock()}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            with state["lock"]:
                state["calls"] += 1
                n = state["calls"]
                status = state["status"]
                ok = state["respond_after"] > 0 and n > state["respond_after"]
            if ok:
                body = json.dumps(
                    {"incident_no": "INC-OK", "state": "created", "accepted_at": "T"},
                    ensure_ascii=False,
                )
            else:
                body = json.dumps({"message": "server busy"}, ensure_ascii=False)
            self.send_response(200 if ok else status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body.encode())))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args: Any) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def _group() -> RootCauseGroup:
    return RootCauseGroup(
        group_id="G-RETRY",
        interface_code="IF-X",
        error_code="E1",
        group_fp="fp-retry",
        state=GroupState.CONFIRMED,
        window_start="S",
        window_end="E",
        evidence_refs=[EvidenceRef("tr", 1, 0, "sha256:" + "e" * 64, "e" * 64)],
    )


def test_5xx_retries_twice_then_pending_writeback(server, tmp_path):
    state, base = server
    state["status"] = 500
    sleeps: list[float] = []
    audit = tmp_path / "audit.jsonl"
    client = ItSMClient(
        base_url=base, token="t", max_retries=2, retry_base_seconds=0.01,
        sleep=sleeps.append, audit_path=audit,
    )
    group = _group()

    result = client.submit_group(group)

    assert result.ok is False
    assert result.error.code == "itsm.server_error"
    assert state["calls"] == 3  # 首次 + 退避 2 次
    assert sleeps == [0.01, 0.02]  # 指数退避
    assert group.state is GroupState.PENDING_WRITEBACK
    rows = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["action"] == "writeback_failed"


def test_4xx_is_not_retried(server, tmp_path):
    state, base = server
    state["status"] = 400
    sleeps: list[float] = []
    client = ItSMClient(
        base_url=base, token="t", max_retries=2, retry_base_seconds=0.01,
        sleep=sleeps.append, audit_path=tmp_path / "audit.jsonl",
    )

    result = client.submit_group(_group())

    assert result.ok is False
    assert result.error.code == "itsm.client_error"
    assert state["calls"] == 1
    assert sleeps == []


def test_5xx_then_success_is_accepted(server, tmp_path):
    state, base = server
    state["status"] = 502
    state["respond_after"] = 2  # 第 3 次返回成功
    sleeps: list[float] = []
    client = ItSMClient(
        base_url=base, token="t", max_retries=2, retry_base_seconds=0.01,
        sleep=sleeps.append, audit_path=tmp_path / "audit.jsonl",
    )
    group = _group()

    result = client.submit_group(group)

    assert result.ok is True
    assert state["calls"] == 3
    assert group.state is GroupState.VENDOR_ACK
    assert group.incident_no == "INC-OK"
