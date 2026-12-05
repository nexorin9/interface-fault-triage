"""任务 18 S1/S3：处理异常整段降级为 keep，计数恒等，整批不中断。"""

from __future__ import annotations

import pytest

from fault_triage.gate import (
    CountIdentityError,
    gate_segment,
    summarize_counts,
    verify_count_identity,
)
from fault_triage.models import FlowRecord, StatusKind, sha256_hex


def make_record(line: int, message: str = "same") -> FlowRecord:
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


def exploding_scorer(records):
    raise RuntimeError("estimator exploded")


def test_estimator_exception_degrades_whole_segment_without_raising():
    records = [make_record(i) for i in range(1, 6)]
    result = gate_segment(records, segment_id="SEG-BAD", scorer=exploding_scorer)

    assert result.degraded_count == len(records)
    assert result.kept == len(records)
    assert result.offloaded == 0
    assert all(d.degraded and d.retain and not d.offload for d in result.decisions.values())
    assert result.skips[0].reason == "processing_degraded"
    assert result.identity_ok is True


def test_batch_continues_after_one_degraded_segment():
    good = [make_record(i) for i in range(1, 4)]
    bad = [make_record(100 + i) for i in range(1, 4)]

    good_result = gate_segment(good, segment_id="SEG-GOOD")
    bad_result = gate_segment(bad, segment_id="SEG-BAD", scorer=exploding_scorer)

    summary = summarize_counts([good_result, bad_result])
    assert summary["total"] == 6
    assert summary["kept"] + summary["offloaded"] == 6
    assert summary["degraded"] == 3
    assert summary["total"] == summary["kept"] + summary["offloaded"] + summary["quarantined"]


def test_count_identity_failure_marks_batch_failed():
    assert verify_count_identity(10, 7, 2, 1) is True
    with pytest.raises(CountIdentityError, match="计数恒等不成立"):
        verify_count_identity(10, 7, 2, 0)
