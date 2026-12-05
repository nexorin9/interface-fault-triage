"""任务 50：空输入 / 只有成功行 / 只有一行非法行三种边界不崩溃。"""

from __future__ import annotations

from fault_triage.boundary import (
    EMPTY_INPUT_HINT,
    ONLY_FAULT_HINT,
    ONLY_SUCCESS_HINT,
    describe_input,
)
from fault_triage.models import FlowRecord, StatusKind


def _rec(line, *, fault):
    return FlowRecord(
        ts="2026-11-19T01:00:00Z", interface_code="HIS-002", direction="INBOUND",
        status="ERROR" if fault else "200",
        status_kind=StatusKind.ERROR if fault else StatusKind.OK,
        status_code=500 if fault else 200, latency_ms=10,
        raw_status="ERROR" if fault else "200", raw_latency="10", raw_unit="ms",
        error_code="E1001" if fault else "", error_message="boom" if fault else "ok",
        trace_id="", raw_ref="", raw_sha256=f"h{line}", source_line_no=line,
        source_byte_offset=0, source_kind="test", adapter="test", raw_text="x",
    )


def test_empty_input_gives_readable_hint():
    assert describe_input([]) == EMPTY_INPUT_HINT
    assert "未生成取证包" in EMPTY_INPUT_HINT


def test_only_success_rows_gives_readable_hint():
    assert describe_input([_rec(1, fault=False), _rec(2, fault=False)]) == ONLY_SUCCESS_HINT
    assert "只有成功行" in ONLY_SUCCESS_HINT


def test_single_fault_row_gives_readable_hint():
    assert describe_input([_rec(1, fault=True)]) == ONLY_FAULT_HINT
    assert "单独成组" in ONLY_FAULT_HINT


def test_normal_batch_has_no_special_hint():
    assert describe_input([_rec(1, fault=True), _rec(2, fault=True)]) == ""
