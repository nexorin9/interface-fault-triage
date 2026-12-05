"""任务 41：回执三字段校验、pending_writeback 与只增不改审计行。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup
from fault_triage.outbound.itsm import ItSMClient, ItsmError, parse_receipt

GOOD = {"incident_no": "INC-R-001", "state": "created", "accepted_at": "2026-11-19T08:20:00Z"}


@pytest.fixture
def server():
    state: dict[str, Any] = {"body": dict(GOOD), "calls": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            state["calls"].append(json.loads(raw))
            payload = json.dumps(state["body"], ensure_ascii=False)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload.encode())))
            self.end_headers()
            self.wfile.write(payload.encode())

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
        group_id="G-R",
        interface_code="LIS-010-检验回传",
        error_code="E1001",
        group_fp="fp-r",
        state=GroupState.CONFIRMED,
        window_start="S",
        window_end="E",
        evidence_refs=[EvidenceRef("tr-r", 7, 20, "sha256:" + "d" * 64, "d" * 64)],
    )


def test_good_receipt_advances_to_vendor_ack(server, tmp_path):
    state, base = server
    audit = tmp_path / "audit.jsonl"
    client = ItSMClient(base_url=base, token="t", max_retries=0, audit_path=audit)
    group = _group()

    result = client.submit_group(group)

    assert result.ok is True
    assert group.state is GroupState.VENDOR_ACK
    assert group.incident_no == GOOD["incident_no"]
    rows = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert [row["action"] for row in rows] == ["outbound_submit", "receipt_accepted"]
    assert rows[0]["from_state"] == "confirmed" and rows[0]["to_state"] == "ticket_opened"
    assert rows[1]["from_state"] == "ticket_opened" and rows[1]["to_state"] == "vendor_ack"


def test_bad_receipt_sets_pending_writeback_and_audit_row(server, tmp_path):
    state, base = server
    state["body"] = {"incident_no": "INC-R-002", "state": "created"}  # 缺 accepted_at
    audit = tmp_path / "audit.jsonl"
    client = ItSMClient(base_url=base, token="t", max_retries=0, audit_path=audit)
    group = _group()

    result = client.submit_group(group)

    assert result.ok is False
    assert result.error.code == "itsm.receipt_mismatch"
    assert group.state is GroupState.PENDING_WRITEBACK
    assert group.state is not GroupState.VENDOR_ACK
    rows = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["action"] == "writeback_failed"
    assert row["to_state"] == "pending_writeback"
    assert row["request_body"]["sha256"] and row["request_body"]["excerpt"]
    assert "INC-R-002" in row["response_excerpt"]  # 响应体前 200 字原文留痕


def test_audit_rows_are_append_only_across_reruns(server, tmp_path):
    state, base = server
    audit = tmp_path / "audit.jsonl"
    client = ItSMClient(base_url=base, token="t", max_retries=0, audit_path=audit)

    client.submit_group(_group())
    first = audit.read_text(encoding="utf-8")
    state["body"] = {"incident_no": "INC-R-003", "state": "created"}  # 制造第二次失败
    client2 = ItSMClient(base_url=base, token="t", max_retries=0, audit_path=audit)
    client2.submit_group(_group())
    second = audit.read_text(encoding="utf-8")

    assert second.startswith(first)
    assert len(second.splitlines()) > len(first.splitlines())


def test_parse_receipt_rejects_wrong_types():
    for bad in (
        {"incident_no": 123, "state": "created", "accepted_at": "T"},
        {"incident_no": "X", "state": "unknown", "accepted_at": "T"},
        ["not", "a", "dict"],
    ):
        with pytest.raises(ItsmError) as exc:
            parse_receipt(bad)
        assert exc.value.code == "itsm.receipt_mismatch"
