"""任务 20 S1/S2/S4：L1 按 (接口, error_code) 分桶，跨接口不并组，空码不进 L1。"""

from __future__ import annotations

import hashlib

from fault_triage.merge.deterministic import group_fp_for, merge_l1
from fault_triage.models import FlowRecord, GroupState, StatusKind, sha256_hex


def make_record(
    line: int,
    interface: str,
    error_code: str,
    *,
    fault: bool = True,
    message: str = "fault happened",
) -> FlowRecord:
    raw = f"{line}|{interface}|{error_code}|{message}"
    return FlowRecord(
        ts="2026-10-12T02:14:31Z",
        interface_code=interface,
        direction="OUTBOUND",
        status="ERROR" if fault else "200",
        status_kind=StatusKind.ERROR if fault else StatusKind.OK,
        status_code=500 if fault else 200,
        latency_ms=10,
        raw_status="ERROR" if fault else "200",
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


def test_same_interface_same_error_code_groups():
    records = [
        make_record(1, "HIS-002-住院入参", "E1001"),
        make_record(2, "HIS-002-住院入参", "E1001"),
        make_record(3, "HIS-002-住院入参", "E1002"),
    ]
    groups = merge_l1(records)
    by_code = {g.error_code: g for g in groups}

    assert len(groups) == 2
    assert by_code["E1001"].evidence_count == 2
    assert by_code["E1002"].evidence_count == 1
    assert all(g.state is GroupState.MERGED_CANDIDATE for g in groups)


def test_same_error_code_cross_interface_does_not_merge():
    records = [
        make_record(1, "HIS-002-住院入参", "E1001"),
        make_record(2, "LIS-010-检验回传", "E1001"),
    ]
    groups = merge_l1(records)

    assert len(groups) == 2
    assert groups[0].group_fp != groups[1].group_fp
    assert {g.interface_code for g in groups} == {"HIS-002-住院入参", "LIS-010-检验回传"}


def test_empty_error_code_not_in_l1():
    records = [
        make_record(1, "HIS-003-医保结算", ""),
        make_record(2, "HIS-003-医保结算", "E1001"),
    ]
    groups = merge_l1(records)
    assert all(g.error_code != "" for g in groups)
    assert len(groups) == 1


def test_group_fp_is_sha256_of_interface_and_error_code():
    interface, code = "HIS-002-住院入参", "E1001"
    expected = hashlib.sha256(f"{interface}|{code}".encode("utf-8")).hexdigest()
    assert group_fp_for(interface, code) == expected

    records = [make_record(1, interface, code)]
    assert merge_l1(records)[0].group_fp == expected


def test_success_rows_never_enter_l1():
    records = [
        make_record(1, "HIS-002-住院入参", "E1001", fault=False),
        make_record(2, "HIS-002-住院入参", "E1001"),
    ]
    groups = merge_l1(records)
    assert len(groups) == 1
    assert groups[0].evidence_count == 1
