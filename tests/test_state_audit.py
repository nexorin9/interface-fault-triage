"""任务 25：迁移审计只增不改，含 actor 与时间戳。"""

from __future__ import annotations

import json

import pytest

from fault_triage.merge.state import InvalidTransitionError, transition
from fault_triage.models import GroupState, RootCauseGroup


def make_group(state=GroupState.COLLECTED):
    return RootCauseGroup(
        group_id="G001",
        interface_code="HIS-001",
        error_code="E1",
        group_fp="fp-001",
        state=state,
        window_start="",
        window_end="",
    )


def test_append_only_audit_survives_rerun(tmp_path):
    audit = tmp_path / "out" / "B1" / "state_audit.jsonl"
    for run in (1, 2):
        group = make_group()
        transition(
            group,
            GroupState.MERGED_CANDIDATE,
            actor="merge-engine",
            note=f"第 {run} 次归并",
            audit_path=audit,
        )
        if run == 1:
            first_snapshot = audit.read_text(encoding="utf-8")

    assert audit.read_text(encoding="utf-8").startswith(first_snapshot)
    lines = [
        json.loads(line)
        for line in audit.read_text(encoding="utf-8").splitlines()
    ]
    assert len(lines) == 2
    assert lines[0] == json.loads(first_snapshot.splitlines()[0])
    for record in lines:
        assert {"from", "to", "actor", "ts", "note"} <= set(record)
        assert record["actor"] == "merge-engine"
        assert record["from"] == "collected"
        assert record["to"] == "merged_candidate"
        assert record["ts"]
        assert record["note"].startswith("第 ")


def test_illegal_transition_also_writes_audit_line(tmp_path):
    audit = tmp_path / "audit.jsonl"
    group = make_group()
    with pytest.raises(InvalidTransitionError):
        transition(group, GroupState.VENDOR_ACK, "program", audit_path=audit)
    record = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
    assert record["event"] == "rejected"
    assert record["actor"] == "program"
    assert record["ts"]
    assert record["from"] == "collected"
    assert record["to"] == "vendor_ack"
