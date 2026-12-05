"""任务 50：端到端校验——非法状态跃迁被拒（不推进、不静默忽略）。"""

from __future__ import annotations

import pytest

from fault_triage.merge.state import InvalidTransitionError, transition
from fault_triage.models import GroupState, RootCauseGroup


def _group():
    return RootCauseGroup(
        group_id="G001", interface_code="HIS-002", error_code="E1001",
        group_fp="fp", state=GroupState.COLLECTED,
        window_start="", window_end="",
    )


def test_collected_cannot_jump_to_ticket_opened(tmp_path):
    g = _group()
    audit = tmp_path / "audit.jsonl"
    with pytest.raises(InvalidTransitionError) as exc:
        transition(g, GroupState.TICKET_OPENED, "system", audit_path=audit)
    assert g.state == GroupState.COLLECTED  # 不推进
    assert "非法状态跃迁" in str(exc.value)
    # 拒绝也写审计行（只增不改，不静默忽略）
    assert audit.exists()
    assert "rejected" in audit.read_text(encoding="utf-8")


def test_vendor_ack_requires_receipt(tmp_path):
    g = _group()
    g.state = GroupState.TICKET_OPENED
    with pytest.raises(InvalidTransitionError) as exc:
        transition(g, GroupState.VENDOR_ACK, "system", audit_path=tmp_path / "a.jsonl")
    assert "回执" in str(exc.value)
    assert g.state == GroupState.TICKET_OPENED


def test_confirmed_requires_human_actor(tmp_path):
    g = _group()
    g.state = GroupState.MERGED_CANDIDATE
    with pytest.raises(InvalidTransitionError) as exc:
        transition(g, GroupState.CONFIRMED, "model", audit_path=tmp_path / "a.jsonl")
    assert "人工" in str(exc.value)
    assert g.state == GroupState.MERGED_CANDIDATE
