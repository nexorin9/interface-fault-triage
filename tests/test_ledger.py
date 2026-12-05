"""任务 44：manifest.json / batch_state.json / 只增不改审计行。"""

from __future__ import annotations

import hashlib
import json

from fault_triage.ledger import (
    TOOL_VERSION,
    AuditLog,
    read_batch_state,
    sha256_file,
    write_batch_state,
    write_manifest,
)
from fault_triage.models import GroupState, RootCauseGroup


def _group(index: int, state: GroupState) -> RootCauseGroup:
    return RootCauseGroup(
        group_id=f"G{index:03d}", interface_code="IF-A", error_code="E1",
        group_fp=f"fp-{index}", state=state, window_start="S", window_end="E",
        idempotency_key=f"key-{index}",
        incident_no=f"INC-{index}" if state in (GroupState.TICKET_OPENED, GroupState.VENDOR_ACK) else "",
    )


def test_manifest_records_input_and_artifact_sha256(tmp_path):
    batch_dir = tmp_path / "out" / "B-001"
    batch_dir.mkdir(parents=True)
    input_file = tmp_path / "input.csv"
    input_file.write_text("a,b\n1,2\n", encoding="utf-8")
    artifact = batch_dir / "groups.xlsx"
    artifact.write_bytes(b"fake-xlsx-bytes")

    path = write_manifest(
        batch_dir, batch_id="B-001", window_start="S", window_end="E",
        input_files=[input_file], input_lines=42, artifact_files=[artifact],
    )

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["batch_id"] == "B-001"
    assert data["window_start"] == "S" and data["window_end"] == "E"
    assert data["input_lines"] == 42
    assert data["tool_version"] == TOOL_VERSION
    assert data["inputs"][0]["sha256"] == hashlib.sha256(input_file.read_bytes()).hexdigest()
    assert data["artifacts"][0]["sha256"] == sha256_file(artifact)
    assert data["artifacts"][0]["name"] == "groups.xlsx"


def test_batch_state_records_state_key_and_incident_no(tmp_path):
    groups = [
        _group(1, GroupState.VENDOR_ACK),
        _group(2, GroupState.PENDING_WRITEBACK),
    ]
    path = write_batch_state(tmp_path / "batch_state.json", groups, batch_id="B-002")

    data = read_batch_state(path)
    assert data["batch_id"] == "B-002"
    assert [row["group_id"] for row in data["groups"]] == ["G001", "G002"]
    assert data["groups"][0]["state"] == "vendor_ack"
    assert data["groups"][0]["incident_no"] == "INC-1"
    assert data["groups"][0]["idempotency_key"] == "key-1"
    assert data["groups"][1]["state"] == "pending_writeback"


def test_audit_rows_are_append_only(tmp_path):
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.append("state_transition", "G001", from_state="confirmed", to_state="ticket_opened", actor="client")
    audit.append("outbound_submit", "G001", incident_no="INC-1")
    before = audit.entries()
    assert len(before) == 2
    assert before[0]["actor"] == "client" and before[0]["ts"]

    audit.append("receipt_accepted", "G001", from_state="ticket_opened", to_state="vendor_ack")
    after = audit.entries()
    assert after[:2] == before  # 历史行逐字未变
    assert len(after) == 3
    assert [row["action"] for row in after] == [
        "state_transition", "outbound_submit", "receipt_accepted"
    ]


def test_audit_log_file_is_valid_json_lines(tmp_path):
    audit = AuditLog(tmp_path / "a.jsonl")
    audit.append("x", "y", note="中文")
    line = (tmp_path / "a.jsonl").read_text(encoding="utf-8").strip()
    assert json.loads(line)["note"] == "中文"
