"""任务 26：落单前人工确认闸，confirmed 才允许写 ITSM，闸门不可绕过。"""

from __future__ import annotations

import json

import pytest

from fault_triage.merge.state import (
    ConfirmGateError,
    can_submit,
    confirm_group,
    confirmed_only,
    ensure_confirmed,
)
from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup


def make_group(state=GroupState.MERGED_CANDIDATE, interface="HIS-001"):
    return RootCauseGroup(
        group_id="G001",
        interface_code=interface,
        error_code="E1",
        group_fp="fp-001",
        state=state,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
        evidence_refs=[EvidenceRef("t-1", 128, 4096, "sha256:abc", "abc")],
    )


class FakeItsmTransport:
    """模拟 itsm 客户端底层 HTTP 发送（本任务不实现客户端本体）。"""

    def __init__(self):
        self.submitted = []

    def post_incident(self, group):
        self.submitted.append(group.group_id)
        return {"incident_no": "INC-2026-001"}


def build_outbound_entry(transport):
    """模拟写单入口：闸门在入口内部，直接调用也绕不过。"""

    @confirmed_only
    def submit_incident(group):
        return transport.post_incident(group)

    return submit_incident


def test_unconfirmed_group_is_rejected_with_state_and_human_action(tmp_path):
    group = make_group(GroupState.MERGED_CANDIDATE)
    transport = FakeItsmTransport()
    submit_incident = build_outbound_entry(transport)

    with pytest.raises(ConfirmGateError) as exc:
        submit_incident(group)
    msg = str(exc.value)
    assert "merged_candidate" in msg
    assert "人工确认" in msg or "人工复核" in msg
    assert transport.submitted == []
    assert not can_submit(group)


def test_pending_manual_merge_also_rejected(tmp_path):
    group = make_group(GroupState.PENDING_MANUAL_MERGE)
    transport = FakeItsmTransport()
    with pytest.raises(ConfirmGateError) as exc:
        build_outbound_entry(transport)(group)
    assert "pending_manual_merge" in str(exc.value)
    assert transport.submitted == []


def test_confirmed_group_is_allowed(tmp_path):
    audit = tmp_path / "audit.jsonl"
    group = make_group(GroupState.MERGED_CANDIDATE)
    confirm_group(group, "human:李工", audit_path=audit)
    transport = FakeItsmTransport()

    assert can_submit(group)
    assert ensure_confirmed(group) is group
    assert build_outbound_entry(transport)(group) == {"incident_no": "INC-2026-001"}
    assert transport.submitted == ["G001"]
    assert json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])["actor"] == "human:李工"


def test_direct_call_to_outbound_entry_cannot_bypass_gate(tmp_path):
    """直接调用出站入口（不经过任何上层预检）同样被拒。"""
    group = make_group(GroupState.MERGED_CANDIDATE)
    transport = FakeItsmTransport()

    def raw_outbound_entry(g):
        ensure_confirmed(g)  # 写单入口第一行就是闸
        return transport.post_incident(g)

    with pytest.raises(ConfirmGateError):
        raw_outbound_entry(group)
    assert transport.submitted == []

    confirm_group(group, "人工-张工", audit_path=tmp_path / "audit.jsonl")
    assert raw_outbound_entry(group)["incident_no"] == "INC-2026-001"
    assert transport.submitted == ["G001"]


def test_confirm_gate_rejects_bad_actor(tmp_path):
    from fault_triage.merge.state import InvalidTransitionError

    group = make_group(GroupState.MERGED_CANDIDATE)
    with pytest.raises(InvalidTransitionError):
        confirm_group(group, "model-gateway", audit_path=tmp_path / "audit.jsonl")
    assert group.state == GroupState.MERGED_CANDIDATE
