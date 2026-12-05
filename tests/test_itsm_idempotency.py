"""任务 40：同批重跑只开一张单——幂等键 + 本地台账回填 incident_no。"""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup
from fault_triage.outbound.itsm import IdempotencyLedger, ItSMClient

RECEIPT = {"incident_no": "INC-20261119-007", "state": "created", "accepted_at": "2026-11-19T08:10:00Z"}


@pytest.fixture
def server():
    state: dict[str, Any] = {"calls": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            state["calls"].append({
                "path": self.path,
                "key": next((v for k, v in self.headers.items() if k.lower() == "idempotency-key"), ""),
                "body": json.loads(raw),
            })
            payload = json.dumps(RECEIPT, ensure_ascii=False)
            self.send_response(201)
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
        group_id="G001",
        interface_code="HIS-002-住院入参",
        error_code="E1001",
        group_fp="fp-001",
        state=GroupState.CONFIRMED,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
        evidence_refs=[
            EvidenceRef("tr-001", 128, 4096, "sha256:" + "b" * 64, "b" * 64)
        ],
    )


def test_rerun_hits_idempotency_ledger_and_backfills_incident_no(server, tmp_path):
    state, base = server
    ledger_path = tmp_path / "state" / "idempotency.json"
    audit_path = tmp_path / "out" / "audit.jsonl"

    client1 = ItSMClient(
        base_url=base, token="t", ledger_path=ledger_path,
        audit_path=audit_path, max_retries=0,
    )
    first = client1.submit_group(_group())

    assert first.ok is True and first.skipped is False
    assert first.incident_no == RECEIPT["incident_no"]
    assert len(state["calls"]) == 1
    expected_key = hashlib.sha256(
        "HIS-002-住院入参|2026-11-19T00:00:00Z|2026-11-19T08:00:00Z|fp-001".encode()
    ).hexdigest()
    assert state["calls"][0]["key"] == expected_key

    # 完全一样的第二批：新客户端实例读同一份台账文件，不得再发 POST。
    client2 = ItSMClient(
        base_url=base, token="t", ledger_path=ledger_path,
        audit_path=audit_path, max_retries=0,
    )
    second_group = _group()
    second = client2.submit_group(second_group)

    assert second.ok is True and second.skipped is True
    assert second.incident_no == RECEIPT["incident_no"]
    assert second_group.incident_no == RECEIPT["incident_no"]
    assert second_group.idempotency_key == expected_key
    assert len(state["calls"]) == 1  # 替身只收到 1 次 POST
    assert len(IdempotencyLedger(ledger_path)) == 1

    audit_rows = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    actions = [row["action"] for row in audit_rows]
    assert "outbound_submit" in actions and "idempotency_hit" in actions
    hit = next(row for row in audit_rows if row["action"] == "idempotency_hit")
    assert hit["incident_no"] == RECEIPT["incident_no"]


def test_ledger_file_survives_reload(server, tmp_path):
    state, base = server
    ledger_path = tmp_path / "idem.json"
    client = ItSMClient(base_url=base, token="t", ledger_path=ledger_path, max_retries=0)
    client.submit_group(_group())

    reloaded = IdempotencyLedger(ledger_path)
    key = hashlib.sha256(
        "HIS-002-住院入参|2026-11-19T00:00:00Z|2026-11-19T08:00:00Z|fp-001".encode()
    ).hexdigest()
    assert key in reloaded
    assert reloaded.get(key)["incident_no"] == RECEIPT["incident_no"]
