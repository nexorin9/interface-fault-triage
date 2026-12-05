"""任务 26：结算/医保类缺 trace_id → 证据不足；undecidable → 待人工归并。"""

from __future__ import annotations

import pytest

from fault_triage.merge.state import (
    ConfirmGateError,
    can_submit,
    confirm_group,
    ensure_confirmed,
    is_evidence_sensitive,
    mark_evidence_insufficient,
    mark_undecidable,
    partition_confirmed,
)
from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup


def make_group(
    interface="HIS-002-结算",
    trace_ids=("t-1", ""),
    state=GroupState.MERGED_CANDIDATE,
    group_id="G001",
):
    return RootCauseGroup(
        group_id=group_id,
        interface_code=interface,
        error_code="E1",
        group_fp=f"fp-{group_id}",
        state=state,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
        evidence_refs=[
            EvidenceRef(trace_id, 128 + i, 4096 + i, f"sha256:{i}", str(i))
            for i, trace_id in enumerate(trace_ids)
        ],
    )


def test_settlement_missing_trace_id_is_flagged_and_not_confirmed(tmp_path):
    audit = tmp_path / "audit.jsonl"
    group = make_group()
    assert is_evidence_sensitive(group.interface_code)
    assert mark_evidence_insufficient(group, audit_path=audit) is True

    assert group.state == GroupState.PENDING_MANUAL_MERGE
    assert "证据不足" in group.rationale
    assert getattr(group, "evidence_insufficient", False) is True
    assert not can_submit(group)
    with pytest.raises(ConfirmGateError) as exc:
        ensure_confirmed(group)
    assert "证据不足" in str(exc.value)
    assert "trace_id" in str(exc.value)

    confirmed_group = make_group(
        interface="HIS-001", trace_ids=("t-9",), group_id="G002"
    )
    confirm_group(confirmed_group, "human:王工", audit_path=audit)
    confirmed, pending = partition_confirmed([group, confirmed_group])
    assert confirmed == [confirmed_group]
    assert group in pending
    assert group not in confirmed


def test_complete_trace_id_not_flagged(tmp_path):
    group = make_group(trace_ids=("t-1", "t-2"))
    assert mark_evidence_insufficient(group, audit_path=tmp_path / "a.jsonl") is False
    assert group.state == GroupState.MERGED_CANDIDATE
    assert "证据不足" not in group.rationale


@pytest.mark.parametrize("interface", ["HIS-001", "普通接口", "门诊预约", ""])
def test_non_sensitive_interface_not_flagged(interface, tmp_path):
    group = make_group(interface=interface, trace_ids=("", ""))
    assert is_evidence_sensitive(interface) is False
    assert mark_evidence_insufficient(group, audit_path=tmp_path / "a.jsonl") is False
    assert group.state == GroupState.MERGED_CANDIDATE


@pytest.mark.parametrize("interface", ["HIS-002-结算", "HIS-003-医保", "医保结算-01", "结算查询"])
def test_sensitive_interface_prefixes(interface):
    assert is_evidence_sensitive(interface) is True


def test_evidence_gate_rejects_even_if_state_wrongly_confirmed(tmp_path):
    """闸门不可绕过：即便状态被误置 confirmed，缺 trace_id 仍拒绝出站。"""
    group = make_group(state=GroupState.CONFIRMED)
    with pytest.raises(ConfirmGateError) as exc:
        ensure_confirmed(group)
    assert "证据不足" in str(exc.value)
    assert not can_submit(group)


def test_confirm_group_refuses_insufficient_evidence(tmp_path):
    group = make_group()
    mark_evidence_insufficient(group, audit_path=tmp_path / "a.jsonl")
    with pytest.raises(ConfirmGateError) as exc:
        confirm_group(group, "human:李工", audit_path=tmp_path / "a.jsonl")
    assert "证据不足" in str(exc.value)
    assert group.state == GroupState.PENDING_MANUAL_MERGE
    assert group.state != GroupState.CONFIRMED


def test_undecidable_group_goes_pending_and_is_listed_separately(tmp_path):
    audit = tmp_path / "audit.jsonl"
    group = make_group(interface="HIS-001", trace_ids=("t-1",), group_id="G003")
    mark_undecidable(group, audit_path=audit)
    assert group.state == GroupState.PENDING_MANUAL_MERGE
    assert "undecidable" in group.rationale
    confirmed, pending = partition_confirmed([group])
    assert confirmed == []
    assert pending == [group]
