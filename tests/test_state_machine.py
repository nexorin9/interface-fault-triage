"""任务 25：六态合法链路逐级可走，非法跃迁被拒且不改状态。"""

from __future__ import annotations

import json

import pytest

from fault_triage.merge.state import (
    STATE_CHAIN,
    InvalidTransitionError,
    confirm_group,
    transition,
)
from fault_triage.models import GroupState, RootCauseGroup


def make_group(state=GroupState.COLLECTED):
    return RootCauseGroup(
        group_id="G001",
        interface_code="HIS-001",
        error_code="E1",
        group_fp="fp-001",
        state=state,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
    )


def test_state_chain_matches_spec():
    assert STATE_CHAIN == (
        GroupState.COLLECTED,
        GroupState.MERGED_CANDIDATE,
        GroupState.PENDING_MANUAL_MERGE,
        GroupState.CONFIRMED,
        GroupState.TICKET_OPENED,
        GroupState.VENDOR_ACK,
    )


def test_six_state_chain_walks_step_by_step(tmp_path):
    audit = tmp_path / "state_audit.jsonl"
    group = make_group()
    seen = [group.state]
    for to in STATE_CHAIN[1:]:
        if to is GroupState.CONFIRMED:
            confirm_group(group, "human:王工", audit_path=audit)
        else:
            if to is GroupState.VENDOR_ACK:
                group.incident_no = "INC-2026-001"
            transition(group, to, "itsm-client", note="回执已核验", audit_path=audit)
        seen.append(group.state)
    assert seen == list(STATE_CHAIN)
    lines = audit.read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(STATE_CHAIN) - 1
    assert [json.loads(line)["to"] for line in lines] == [
        s.value for s in STATE_CHAIN[1:]
    ]


def test_illegal_jump_rejected(tmp_path):
    audit = tmp_path / "state_audit.jsonl"
    group = make_group(GroupState.COLLECTED)
    with pytest.raises(InvalidTransitionError) as exc:
        transition(group, GroupState.TICKET_OPENED, "program", audit_path=audit)
    msg = str(exc.value)
    assert "collected" in msg and "ticket_opened" in msg
    assert "非法状态跃迁" in msg
    assert group.state == GroupState.COLLECTED
    record = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
    assert record["event"] == "rejected"
    assert record["reason"] == "illegal_transition"


def test_vendor_ack_without_receipt_rejected(tmp_path):
    audit = tmp_path / "state_audit.jsonl"
    group = make_group(GroupState.TICKET_OPENED)
    with pytest.raises(InvalidTransitionError) as exc:
        transition(group, GroupState.VENDOR_ACK, "itsm-client", audit_path=audit)
    assert "回执" in str(exc.value)
    assert group.state == GroupState.TICKET_OPENED
    record = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
    assert record["reason"] == "missing_receipt"


@pytest.mark.parametrize("actor", ["model", "model-gateway", "system", "auto"])
def test_program_and_model_cannot_confirm(actor, tmp_path):
    group = make_group(GroupState.MERGED_CANDIDATE)
    with pytest.raises(InvalidTransitionError) as exc:
        transition(
            group, GroupState.CONFIRMED, actor, audit_path=tmp_path / "audit.jsonl"
        )
    assert "人工" in str(exc.value)
    assert group.state == GroupState.MERGED_CANDIDATE


def test_same_state_transition_rejected(tmp_path):
    group = make_group(GroupState.MERGED_CANDIDATE)
    with pytest.raises(InvalidTransitionError):
        transition(
            group, GroupState.MERGED_CANDIDATE, "human:王工", audit_path=tmp_path / "a.jsonl"
        )
    assert group.state == GroupState.MERGED_CANDIDATE
