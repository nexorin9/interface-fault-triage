"""任务 21 S4：金标准「措辞相近根因不同」负样本不被 L2 合组。"""

from __future__ import annotations

import json
from pathlib import Path

from fault_triage.merge.deterministic import merge_l2
from fault_triage.models import FlowRecord, StatusKind, sha256_hex

GOLD = Path(__file__).resolve().parent / "gold" / "cases.jsonl"


def make_record(line: int, message: str, error_code: str = "E-SAME") -> FlowRecord:
    raw = f"{line}|{message}"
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


def load_negative_cases() -> list[dict]:
    return [
        json.loads(line)
        for line in GOLD.read_text(encoding="utf-8").splitlines()
        if line.strip()
        and json.loads(line).get("subtype") == "措辞相近根因不同"
        and json.loads(line).get("expected_verdict") == "different_root_cause"
    ]


def test_each_similar_wording_contrast_is_not_merged():
    cases = load_negative_cases()
    assert len(cases) == 15

    for case in cases:
        head, sep, tail = case["input"].partition("；对照：")
        assert sep
        # 甚至故意给两边同一个 error_code：L2 仍按模板判，不应合组
        groups = merge_l2([
            make_record(1, head),
            make_record(2, tail),
        ])
        assert len(groups) == 2, case["case_id"]
        assert all(g.cross_code is False for g in groups)


def test_all_negative_contrasts_form_distinct_groups():
    cases = load_negative_cases()
    records = []
    line = 1
    for case in cases:
        head, _, tail = case["input"].partition("；对照：")
        records.append(make_record(line, head))
        records.append(make_record(line + 1, tail))
        line += 2

    groups = merge_l2(records)
    assert len(groups) == 2 * len(cases)
    assert len({g.group_fp for g in groups}) == len(groups)
