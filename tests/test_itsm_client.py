"""任务 39：ITSM 出站客户端协议验收（本地 HTTP 替身，不联网）。"""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup
from fault_triage.outbound.itsm import (
    ConfirmationRequiredError,
    ItSMClient,
    ItsmError,
    build_payload,
    idempotency_key_for,
)


def _header(headers: dict[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return ""


@pytest.fixture
def server():
    """本地 HTTP 替身：记录每次 POST，按 state 配置响应。"""
    state: dict[str, Any] = {
        "calls": [],
        "status": 200,
        "body": {"incident_no": "INC-20261119-001", "state": "created", "accepted_at": "2026-11-19T08:00:01Z"},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = None
            state["calls"].append({
                "path": self.path,
                "headers": dict(self.headers),
                "body": parsed,
                "raw": raw,
            })
            body = state["body"]
            payload = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload.encode("utf-8"))))
            self.end_headers()
            self.wfile.write(payload.encode("utf-8"))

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
        group_id="G001",
        interface_code="HIS-002-住院入参",
        error_code="E1001",
        group_fp="fp-001",
        state=GroupState.CONFIRMED,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
        evidence_refs=[
            EvidenceRef(
                trace_id="tr-001", log_line=128, log_offset=4096,
                cache_key="sha256:" + "a" * 64, raw_sha256="a" * 64,
            )
        ],
    )


def test_post_path_auth_header_and_body_fields(server, monkeypatch):
    state, base = server
    monkeypatch.setenv("ITSM_TOKEN", "secret-token-39")
    client = ItSMClient(base_url=base + "/", token="secret-token-39", max_retries=0)
    group = _group()
    payload = build_payload(group, evidence_pack_path="out/B-001/取证包.md", submitted_by="早班")
    payload["group_fp"] = "fp-001"  # 内部辅助字段：用于算幂等键，不进规范请求体

    receipt = client.submit_incident(payload)

    assert receipt.incident_no == "INC-20261119-001"
    assert len(state["calls"]) == 1
    call = state["calls"][0]
    assert call["path"] == "/api/v1/incidents"
    assert _header(call["headers"], "Authorization") == "Bearer secret-token-39"
    expected_key = hashlib.sha256(
        "HIS-002-住院入参|2026-11-19T00:00:00Z|2026-11-19T08:00:00Z|fp-001".encode("utf-8")
    ).hexdigest()
    assert _header(call["headers"], "Idempotency-Key") == expected_key

    body = call["body"]
    assert set(body) == {
        "title", "category", "severity", "interface_code", "window_start",
        "window_end", "root_cause_group", "evidence_refs", "evidence_pack_path",
        "submitted_by", "status",
    }
    assert body["title"] == "接口故障取证单 / HIS-002-住院入参 / 2026-11-19T00:00:00Z"
    assert body["category"] == "interface_fault"
    assert body["severity"] in ("high", "medium", "low")
    assert body["status"] == "submitted"
    assert body["evidence_pack_path"] == "out/B-001/取证包.md"
    assert body["evidence_refs"][0] == {
        "trace_id": "tr-001",
        "log_line": 128,
        "log_offset": 4096,
        "cache_key": "sha256:" + "a" * 64,
    }


def test_credentials_read_from_env(server, monkeypatch):
    state, base = server
    monkeypatch.setenv("ITSM_BASE_URL", base)
    monkeypatch.setenv("ITSM_TOKEN", "env-token-39")
    client = ItSMClient(max_retries=0)

    client.submit_incident(build_payload(_group()))

    call = state["calls"][0]
    assert call["path"] == "/api/v1/incidents"
    assert _header(call["headers"], "Authorization") == "Bearer env-token-39"


def test_401_and_5xx_map_to_distinct_codes(server):
    state, base = server
    client = ItSMClient(base_url=base, token="t", max_retries=0)
    payload = build_payload(_group())

    state["status"] = 401
    with pytest.raises(ItsmError) as auth_exc:
        client.submit_incident(payload)
    assert auth_exc.value.code == "itsm.auth_failed"
    assert "401" in str(auth_exc.value)

    state["status"] = 503
    with pytest.raises(ItsmError) as server_exc:
        client.submit_incident(payload)
    assert server_exc.value.code == "itsm.server_error"
    assert server_exc.value.code != auth_exc.value.code


def test_non_schema_response_is_not_success(server):
    state, base = server
    client = ItSMClient(base_url=base, token="t", max_retries=0)
    state["body"] = {"incident_no": "INC-1", "state": "created"}  # 缺 accepted_at

    with pytest.raises(ItsmError) as exc:
        client.submit_incident(build_payload(_group()))
    assert exc.value.code == "itsm.receipt_mismatch"
    assert "accepted_at" in str(exc.value)


def test_unconfirmed_group_cannot_bypass_confirm_gate(server):
    state, base = server
    client = ItSMClient(base_url=base, token="t", max_retries=0)
    group = _group()
    group.state = GroupState.MERGED_CANDIDATE

    with pytest.raises(ConfirmationRequiredError):
        client.submit_incident(build_payload(group), group=group)
    assert state["calls"] == []


def test_idempotency_key_helper_is_sha256_of_join():
    key = idempotency_key_for("IF", "S", "E", "FP")
    assert key == hashlib.sha256(b"IF|S|E|FP").hexdigest()
    assert len(key) == 64
