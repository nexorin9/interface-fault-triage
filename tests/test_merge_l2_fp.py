"""任务 21 S5：同模板不同错误码集合的 group_fp 不碰撞。"""

from __future__ import annotations

import hashlib

from fault_triage.merge.deterministic import group_fp_for_l2, merge_l2
from fault_triage.models import FlowRecord, StatusKind, sha256_hex

TEMPLATE = "upstream timeout after <NUM>ms"


def make_record(line: int, error_code: str, message: str = "upstream timeout after 30000ms") -> FlowRecord:
    raw = f"{line}|{error_code}|{message}"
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


def test_different_error_code_sets_do_not_collide():
    first = [make_record(1, "E1001"), make_record(2, "E1002")]
    second = [make_record(3, "E1001"), make_record(4, "E2002")]

    fp_a = merge_l2(first)[0].group_fp
    fp_b = merge_l2(second)[0].group_fp
    assert fp_a != fp_b


def test_single_vs_double_code_sets_do_not_collide():
    fp_one = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, ["E1001"])
    fp_two = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, ["E1001", "E1002"])
    assert fp_one != fp_two


def test_empty_code_set_differs_from_non_empty():
    fp_empty = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, [])
    fp_non_empty = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, ["E1001"])
    assert fp_empty != fp_non_empty


def test_code_set_order_and_duplicates_are_stable():
    fp_a = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, ["E1002", "E1001", "E1001"])
    fp_b = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, ["E1001", "E1002"])
    assert fp_a == fp_b

    expected = hashlib.sha256(
        f"HIS-003-医保结算|{TEMPLATE}|E1001,E1002".encode("utf-8")
    ).hexdigest()
    assert fp_a == expected


def test_different_interface_or_template_do_not_collide():
    base = group_fp_for_l2("HIS-003-医保结算", TEMPLATE, ["E1001"])
    other_iface = group_fp_for_l2("LIS-010-检验回传", TEMPLATE, ["E1001"])
    other_tpl = group_fp_for_l2("HIS-003-医保结算", "connection refused <NUM>", ["E1001"])
    assert len({base, other_iface, other_tpl}) == 3
