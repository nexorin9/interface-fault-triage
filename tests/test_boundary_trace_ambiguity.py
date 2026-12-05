"""任务 50：trace_id 跨接口歧义拒绝归组。"""

from __future__ import annotations

from fault_triage.boundary import (
    detect_trace_ambiguity,
    partition_ambiguous,
)
from fault_triage.models import FlowRecord, StatusKind
from fault_triage.merge.deterministic import merge_l1


def _rec(line, *, trace="T1", iface="HIS-002", fault=True, code="E1001"):
    return FlowRecord(
        ts="2026-11-19T01:00:00Z", interface_code=iface, direction="INBOUND",
        status="ERROR" if fault else "200",
        status_kind=StatusKind.ERROR if fault else StatusKind.OK,
        status_code=500 if fault else 200, latency_ms=10,
        raw_status="ERROR" if fault else "200", raw_latency="10", raw_unit="ms",
        error_code=code if fault else "", error_message="boom" if fault else "ok",
        trace_id=trace, raw_ref="", raw_sha256=f"h{line}", source_line_no=line,
        source_byte_offset=line * 10, source_kind="test", adapter="test",
        raw_text=f"line {line}",
    )


def test_same_trace_across_interfaces_is_ambiguous():
    records = [
        _rec(1, trace="T-X", iface="HIS-002"),
        _rec(2, trace="T-X", iface="LIS-010"),
        _rec(3, trace="T-Y", iface="HIS-002"),
    ]
    report = detect_trace_ambiguity(records)
    assert report.count == 2
    assert [a.trace_id for a in report.ambiguous] == ["T-X"]
    assert set(report.ambiguous[0].interfaces) == {"HIS-002", "LIS-010"}
    assert "实体歧义" in report.ambiguous[0].reason


def test_ambiguous_lines_excluded_from_merge():
    records = [
        _rec(1, trace="T-X", iface="HIS-002"),
        _rec(2, trace="T-X", iface="LIS-010"),
        _rec(3, trace="T-Y", iface="HIS-002"),
        _rec(4, trace="T-Z", iface="HIS-002"),
    ]
    clean, ambiguous, report = partition_ambiguous(records)
    assert [r.source_line_no for r in ambiguous] == [1, 2]
    assert report.count == 2
    assert [r.source_line_no for r in clean] == [3, 4]
    # 歧义行不进任何候选组：T-X 不会出现在归并结果里。
    groups = merge_l1(clean)
    all_lines = {ref.log_line for g in groups for ref in g.evidence_refs}
    assert 1 not in all_lines and 2 not in all_lines
    assert 3 in all_lines and 4 in all_lines


def test_same_trace_same_interface_not_ambiguous():
    records = [_rec(1, trace="T", iface="HIS-002"), _rec(2, trace="T", iface="HIS-002")]
    report = detect_trace_ambiguity(records)
    assert report.count == 0


def test_ambiguous_report_as_dict_is_machine_readable():
    records = [_rec(1, trace="T-X", iface="A"), _rec(2, trace="T-X", iface="B")]
    d = detect_trace_ambiguity(records).as_dict()
    assert d["count"] == 2
    assert d["items"][0]["reason"]
    assert set(d["items"][0]["source_lines"]) == {1, 2}
