"""任务 20 S5：每组证据带 source_line_no 与 sha256，行数与源记录对得上。"""

from __future__ import annotations

from fault_triage.merge.deterministic import merge_l1
from fault_triage.models import FlowRecord, StatusKind, sha256_hex


def make_record(line: int, interface: str, error_code: str) -> FlowRecord:
    raw = f"line-{line}|{interface}|{error_code}|boom"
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
        error_message="boom",
        trace_id=f"tr-{line:04d}",
        raw_ref="",
        raw_sha256=sha256_hex(raw.encode("utf-8")),
        source_line_no=line,
        source_byte_offset=line * 100,
        source_kind="file_drop_jsonl",
        adapter="jsonl",
        raw_text=raw,
    )


def test_evidence_refs_carry_line_number_and_sha256():
    records = [
        make_record(11, "HIS-002-住院入参", "E1001"),
        make_record(7, "HIS-002-住院入参", "E1001"),
        make_record(3, "HIS-002-住院入参", "E1001"),
    ]
    groups = merge_l1(records)
    assert len(groups) == 1
    group = groups[0]

    lines = [ref.log_line for ref in group.evidence_refs]
    assert lines == [3, 7, 11]  # 组内按行号排序
    assert group.evidence_count == len(records)
    for ref in group.evidence_refs:
        assert ref.log_line > 0
        assert ref.log_offset > 0
        assert ref.cache_key.startswith("sha256:")
        assert len(ref.raw_sha256) == 64


def test_evidence_count_matches_source_records_across_groups():
    records = (
        [make_record(i, "HIS-002-住院入参", "E1001") for i in range(1, 5)]
        + [make_record(100 + i, "LIS-010-检验回传", "E1001") for i in range(1, 3)]
        + [make_record(200 + i, "HIS-002-住院入参", "E2002") for i in range(1, 6)]
    )
    groups = merge_l1(records)
    assert sum(g.evidence_count for g in groups) == len(records)

    seen = {ref.log_line for g in groups for ref in g.evidence_refs}
    assert seen == {rec.source_line_no for rec in records}
