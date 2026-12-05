"""任务 22 S1-S5：L3 模型语义判定只写草稿列，不改状态，不可达退回 L1/L2。"""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from fault_triage.merge.deterministic import merge_l1, merge_l2
from fault_triage.merge.semantic import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    MODEL_SCHEMA,
    SemanticProtocolError,
    apply_semantic,
    build_request,
    mark_pending_manual_merge,
    parse_verdict,
    representative_messages,
)
from fault_triage.models import FlowRecord, GroupState, StatusKind, sha256_hex


def make_record(line: int, message: str, error_code: str = "E1001") -> FlowRecord:
    raw = f"{line}|{message}"
    return FlowRecord(
        ts="2026-10-12T02:14:31Z",
        interface_code="HIS-003-医保结算",
        direction="OUTBOUND",
        status="ERROR",
        status_kind=StatusKind.ERROR,
        status_code=500,
        latency_ms=10,
        raw_status="ERROR",
        raw_latency="10",
        raw_unit="ms",
        error_code=error_code,
        error_message=message,
        trace_id=f"tr-{line:04d}",
        raw_ref="",
        raw_sha256=sha256_hex(raw.encode("utf-8")),
        source_line_no=line,
        source_byte_offset=line * 100,
        source_kind="file_drop_jsonl",
        adapter="jsonl",
        raw_text=raw,
    )


class Gateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.complete_json = Mock(side_effect=self._respond)

    def _respond(self, messages, schema):
        value = self.responses.pop(0) if self.responses else {}
        if isinstance(value, Exception):
            raise value
        return value


def verdict(group_id: str, value: str, confidence: float = 0.9) -> dict:
    return {
        "group_id": group_id,
        "verdict": value,
        "confidence": confidence,
        "canonical_signature": "SIG-TIMEOUT-POOL",
        "rationale": "两条消息均指向同一连接池耗尽根因",
    }


def test_representative_messages_limits_and_truncation():
    records = [make_record(i, "x" * 700) for i in range(1, 11)]
    messages = representative_messages(records)
    assert len(messages) == 8
    assert all(len(m) == 512 for m in messages)


def test_request_carries_messages_codes_and_template():
    records = [
        make_record(1, "upstream timeout after 30000ms", "E1001"),
        make_record(2, "upstream timeout after 45000ms", "E2002"),
    ]
    group = merge_l2(records)[0]
    messages = build_request(group, records)

    payload = json.loads(messages[1]["content"])
    assert messages[0]["role"] == "system"
    assert payload["group_id"] == group.group_id
    assert payload["error_codes"] == ["E1001", "E2002"]
    assert "<NUM>" in payload["template"]
    assert len(payload["representative_messages"]) == 2
    assert all(len(m) <= 512 for m in payload["representative_messages"])


def test_parse_verdict_rejects_bad_schema():
    with pytest.raises(SemanticProtocolError):
        parse_verdict({"group_id": "G001"})
    with pytest.raises(SemanticProtocolError):
        parse_verdict(verdict("G001", "maybe"))
    with pytest.raises(SemanticProtocolError):
        parse_verdict(verdict("G001", "same_root_cause", 1.5))
    with pytest.raises(SemanticProtocolError):
        parse_verdict(verdict("G001", "same_root_cause"), expected_group_id="G002")

    parsed = parse_verdict(verdict("G001", "same_root_cause"))
    assert parsed.verdict == "same_root_cause"


def test_same_verdict_only_fills_draft_columns_and_keeps_state():
    records = [make_record(1, "upstream timeout after 30000ms")]
    group = merge_l1(records)[0]
    frozen = {
        key: value
        for key, value in group.__dict__.items()
        if key not in {"attribution_draft", "candidate_groups"}
    }
    gateway = Gateway([verdict(group.group_id, "same_root_cause")])

    outcome = apply_semantic([group], gateway, records)

    assert group.state is GroupState.MERGED_CANDIDATE
    assert group.attribution_draft.startswith("两条消息")
    assert group.candidate_groups == ["SIG-TIMEOUT-POOL"]
    assert group.group_id not in outcome.needs_manual_merge
    assert gateway.complete_json.call_count == 1
    assert gateway.complete_json.call_args.args[1] == MODEL_SCHEMA
    # 除两列之外没有任何业务列被改动
    for key, value in frozen.items():
        assert group.__dict__[key] is value


def test_undecidable_and_low_confidence_go_to_manual_merge_list():
    records = [make_record(1, "upstream timeout after 30000ms")]
    groups = [
        merge_l1(records)[0],
        merge_l1([make_record(2, "boom", "E1002")])[0],
    ]
    groups[1].group_id = "G002"
    gateway = Gateway([
        verdict("G001", "undecidable"),
        verdict("G002", "same_root_cause", DEFAULT_CONFIDENCE_THRESHOLD - 0.1),
    ])

    outcome = apply_semantic(groups, gateway, records)

    assert set(outcome.needs_manual_merge) == {"G001", "G002"}
    assert all(g.state is GroupState.MERGED_CANDIDATE for g in groups)
    assert mark_pending_manual_merge(groups, outcome.needs_manual_merge) == 2
    assert all(g.state is GroupState.PENDING_MANUAL_MERGE for g in groups)


def test_model_500_falls_back_to_deterministic_and_does_not_block_pack():
    records = [
        make_record(1, "upstream timeout after 30000ms", "E1001"),
        make_record(2, "boom on settlement", "E2002"),
    ]
    groups = merge_l1(records) + merge_l2(records)
    gateway = Gateway([RuntimeError("HTTP 500") for _ in groups])

    # 模型全挂，主路径仍拿到确定性分组，不抛栈
    outcome = apply_semantic(groups, gateway, records)

    assert groups  # L1/L2 结果仍在，可继续出包
    assert all(g.state is GroupState.MERGED_CANDIDATE for g in groups)
    assert len(outcome.degraded_group_ids) == len(groups)
    assert all("归因草稿未生成" in g.attribution_draft for g in groups)
    assert set(outcome.needs_manual_merge) == set(outcome.degraded_group_ids)


def test_protocol_error_is_treated_as_degraded_not_state_change():
    records = [make_record(1, "upstream timeout after 30000ms")]
    group = merge_l1(records)[0]
    gateway = Gateway([{"group_id": group.group_id, "verdict": "nonsense"}])

    outcome = apply_semantic([group], gateway, records)

    assert group.group_id in outcome.degraded_group_ids
    assert group.state is GroupState.MERGED_CANDIDATE
