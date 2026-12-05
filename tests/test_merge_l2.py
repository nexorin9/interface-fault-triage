"""任务 21 S1/S3：L2 按归一模板聚类，跨错误码标 cross_code，不同模板不合组。"""

from __future__ import annotations

from fault_triage.merge.deterministic import (
    group_fp_for_l2,
    merge_l1,
    merge_l2,
    merge_l2_uncovered,
)
from fault_triage.models import FlowRecord, GroupState, StatusKind, sha256_hex


def make_record(
    line: int,
    interface: str,
    error_code: str,
    message: str,
) -> FlowRecord:
    raw = f"{line}|{interface}|{error_code}|{message}"
    return FlowRecord(
        ts="2026-10-12T02:14:31Z",
        interface_code=interface,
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


def test_same_template_cross_error_code_merges_with_cross_code_flag():
    records = [
        make_record(1, "HIS-003-医保结算", "E1001", "upstream timeout after 30000ms"),
        make_record(2, "HIS-003-医保结算", "E2002", "upstream timeout after 45000ms"),
        make_record(3, "HIS-003-医保结算", "E1001", "upstream timeout after 1000ms"),
    ]
    groups = merge_l2(records)

    assert len(groups) == 1
    group = groups[0]
    assert group.cross_code is True
    assert group.evidence_count == 3
    assert group.state is GroupState.MERGED_CANDIDATE
    assert "经验推断" in group.rationale
    assert [ref.log_line for ref in group.evidence_refs] == [1, 2, 3]
    assert all(len(ref.raw_sha256) == 64 for ref in group.evidence_refs)


def test_different_templates_do_not_merge():
    records = [
        make_record(1, "HIS-003-医保结算", "E1001", "connection refused by peer"),
        make_record(2, "HIS-003-医保结算", "E1001", "connection reset by peer"),
        make_record(3, "HIS-003-医保结算", "E1001", "certificate expired"),
    ]
    groups = merge_l2(records)
    assert len(groups) == 3
    assert all(g.cross_code is False for g in groups)


def test_cross_interface_does_not_merge_even_with_same_template():
    records = [
        make_record(1, "HIS-003-医保结算", "E1001", "upstream timeout after 30000ms"),
        make_record(2, "LIS-010-检验回传", "E1001", "upstream timeout after 45000ms"),
    ]
    groups = merge_l2(records)
    assert len(groups) == 2
    assert groups[0].group_fp != groups[1].group_fp


def test_uncovered_records_with_empty_error_code_are_grouped_by_template():
    records = [
        make_record(1, "HIS-003-医保结算", "", "gateway timeout waiting for 结算-0031"),
        make_record(2, "HIS-003-医保结算", "", "gateway timeout waiting for 结算-0042"),
        make_record(3, "HIS-003-医保结算", "E1001", "covered by l1"),
    ]
    l1_groups = merge_l1(records)
    uncovered = merge_l2_uncovered(records, l1_groups)

    assert len(uncovered) == 1
    assert uncovered[0].evidence_count == 2
    assert uncovered[0].cross_code is False
    assert all(ref.log_line in (1, 2) for ref in uncovered[0].evidence_refs)


def test_group_fp_uses_template_and_error_code_set():
    records = [
        make_record(1, "HIS-003-医保结算", "E1001", "upstream timeout after 30000ms"),
        make_record(2, "HIS-003-医保结算", "E2002", "upstream timeout after 45000ms"),
    ]
    group = merge_l2(records)[0]
    from fault_triage.merge.normalize import normalize

    template = normalize(records[0].error_message).template
    assert group.group_fp == group_fp_for_l2(
        "HIS-003-医保结算", template, ["E1001", "E2002"]
    )
