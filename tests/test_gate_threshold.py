"""任务 17 S4：冗余分阈值门控 + 重排比已足够整段跳过。"""

from __future__ import annotations

import pytest

from fault_triage.gate import (
    DEFAULT_BLOAT_THRESHOLD,
    DEFAULT_OFFLOAD_FALLBACK_RATIO,
    decide,
    gate_segment,
    score_success_rows,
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


def test_high_redundancy_offloads_low_redundancy_skips():
    words = [
        "alpha", "beta", "gamma", "delta", "epsilon",
        "zeta", "eta", "theta", "iota", "kappa",
    ]
    repeated = [make_record(i, "call ok, code 200") for i in range(1, 11)]
    unique = [make_record(100 + i, f"unique response kind {word}") for i, word in enumerate(words, start=1)]

    scores = score_success_rows(repeated + unique)
    repeated_decisions = [decide(r, scores[r.source_line_no]) for r in repeated]
    unique_decisions = [decide(r, scores[r.source_line_no]) for r in unique]

    assert all(d.offload for d in repeated_decisions)
    assert all(d.retain and d.skipped for d in unique_decisions)
    assert all(d.score >= DEFAULT_BLOAT_THRESHOLD for d in repeated_decisions)
    assert all(d.score < DEFAULT_BLOAT_THRESHOLD for d in unique_decisions)


def test_reformat_ratio_sufficient_skips_whole_segment():
    records = [make_record(i, "call ok, code 200") for i in range(1, 11)]
    scores = {r.source_line_no: 1.0 for r in records}

    result = gate_segment(
        records,
        scores,
        segment_id="SEG-HIGH",
        reformat_ratio=DEFAULT_OFFLOAD_FALLBACK_RATIO + 0.01,
    )

    assert result.offloaded == 0
    assert result.kept == len(records)
    assert len(result.skips) == 1
    assert result.skips[0].reason == "reformat_ratio_sufficient"
    assert result.identity_ok is True


def test_below_threshold_skips_whole_segment_without_error():
    records = [make_record(i, word) for i, word in enumerate(
        ["alpha", "beta", "gamma", "delta", "epsilon"], start=1
    )]
    result = gate_segment(records, segment_id="SEG-LOW")

    assert result.offloaded == 0
    assert result.kept == len(records)
    assert result.skips[0].reason == "low_redundancy"
    assert result.identity_ok is True


def test_exact_threshold_is_offloaded():
    rec = make_record(1, "same")
    decision = decide(rec, DEFAULT_BLOAT_THRESHOLD)
    assert decision.offload is True
    assert decision.retain is False


if __name__ == "__main__":
    pytest.main([__file__])
