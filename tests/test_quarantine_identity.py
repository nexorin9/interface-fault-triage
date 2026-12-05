"""任务 18 S2/S5：隔离行带行号与原因；三路径计数恒等。"""

from __future__ import annotations

import pytest

from fault_triage.gate import CountIdentityError, SegmentResult
from fault_triage.quarantine import (
    count_batch,
    quarantine_lines,
    quarantine_row,
    quarantine_truncated,
    verify_count_identity,
)
from fault_triage.models import QuarantinedRow


def make_segment(count: int) -> SegmentResult:
    """构造一段只有 retained 行的门控结果（简化计数用）。"""
    from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD, GateDecision

    result = SegmentResult(segment_id="SEG")
    for line in range(1, count + 1):
        result.decisions[line] = GateDecision(
            retain=True,
            offload=False,
            reason="kept",
            score=0.0,
            threshold=DEFAULT_BLOAT_THRESHOLD,
        )
    return result


def test_quarantine_row_keeps_line_number_and_reason():
    row = quarantine_row(7, '{"bad":', "parse_error:JSONDecodeError")
    assert isinstance(row, QuarantinedRow)
    assert row.source_line_no == 7
    assert row.reason == "parse_error:JSONDecodeError"
    assert row.raw_line == '{"bad":'

    truncated = quarantine_truncated(9, "line,cu")
    assert truncated.reason == "truncated_row"
    assert truncated.source_line_no == 9

    with pytest.raises(ValueError):
        quarantine_row(0, "x", "some reason")
    with pytest.raises(ValueError):
        quarantine_row(1, "x", "")


def test_quarantine_lines_classifies_each_failure_with_line_number():
    import json

    lines = [
        '{"ok": 1}',
        '{"broken": ',
        '{"ok": 2}',
        "not json at all",
    ]

    result = quarantine_lines(lines, json.loads, reason_prefix="parse_error")

    assert result.total == 4
    assert result.kept == 2
    assert result.quarantined == 2
    assert [r.source_line_no for r in result.rows] == [2, 4]
    assert all(r.reason.startswith("parse_error:") for r in result.rows)
    assert result.identity_ok is True


def test_identity_holds_on_normal_partial_and_total_failure():
    # 正常批：10 行全部成功解析
    normal = count_batch(10, [make_segment(10)], [])
    assert (normal.total, normal.kept, normal.offloaded, normal.quarantined) == (10, 10, 0, 0)
    assert normal.identity_ok is True

    # 部分失败：10 行里 7 行成功、3 行隔离
    q_rows = [quarantine_row(i, "bad", "parse_error") for i in (8, 9, 10)]
    partial = count_batch(10, [make_segment(7)], q_rows)
    assert (partial.total, partial.kept, partial.offloaded, partial.quarantined) == (10, 7, 0, 3)
    assert partial.identity_ok is True

    # 全失败：5 行全部隔离
    all_bad = [quarantine_row(i, "bad", "parse_error") for i in range(1, 6)]
    total_fail = count_batch(5, [], all_bad)
    assert (total_fail.total, total_fail.kept, total_fail.offloaded, total_fail.quarantined) == (5, 0, 0, 5)
    assert total_fail.identity_ok is True


def test_identity_violation_raises():
    with pytest.raises(CountIdentityError):
        count_batch(10, [make_segment(7)], [])
    with pytest.raises(CountIdentityError):
        verify_count_identity(10, 7, 1, 1)
