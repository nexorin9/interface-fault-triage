"""任务 17 S5：每条 skip 都有 (segment_id, reason, score, threshold)，reason 合法。"""

from __future__ import annotations

import pytest

from fault_triage.gate import (
    DEFAULT_BLOAT_THRESHOLD,
    SKIP_REASONS,
    decide,
    gate_segment,
    make_skip,
)
from fault_triage.models import FlowRecord, StatusKind, sha256_hex


def make_record(line: int, message: str) -> FlowRecord:
    raw = f"{line}|{message}"
    return FlowRecord(
        ts="2026-10-12T02:14:31Z",
        interface_code="HIS-002-住院入参",
        direction="OUTBOUND",
        status="200",
        status_kind=StatusKind.OK,
        status_code=200,
        latency_ms=10,
        raw_status="200",
        raw_latency="10",
        raw_unit="ms",
        error_code="",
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


def assert_valid_skip(skip, segment_id: str) -> None:
    assert skip.segment_id == segment_id
    assert skip.reason in SKIP_REASONS
    assert isinstance(skip.score, float)
    assert skip.threshold == DEFAULT_BLOAT_THRESHOLD


def test_low_redundancy_skip_record():
    records = [make_record(i, w) for i, w in enumerate(
        ["alpha", "beta", "gamma"], start=1
    )]
    result = gate_segment(records, segment_id="SEG-LOW")
    assert len(result.skips) == 1
    assert_valid_skip(result.skips[0], "SEG-LOW")
    assert result.skips[0].reason == "low_redundancy"
    assert result.skips[0].score < result.skips[0].threshold


def test_reformat_skip_record():
    records = [make_record(i, "same") for i in range(1, 4)]
    result = gate_segment(
        records,
        {r.source_line_no: 0.9 for r in records},
        segment_id="SEG-REFORMAT",
        reformat_ratio=0.95,
    )
    assert len(result.skips) == 1
    assert_valid_skip(result.skips[0], "SEG-REFORMAT")
    assert result.skips[0].reason == "reformat_ratio_sufficient"
    assert result.skips[0].score >= result.skips[0].threshold


def test_every_skipped_decision_exposes_a_valid_reason_key():
    rec = make_record(1, "alpha")
    decision = decide(rec, 0.0)
    assert decision.skipped is True
    assert decision.skip_reason in SKIP_REASONS
    assert decision.gate_reason


def test_invalid_reason_is_rejected():
    with pytest.raises(ValueError, match="非法 skip reason"):
        make_skip("SEG-BAD", "whatever", 0.1, DEFAULT_BLOAT_THRESHOLD)
