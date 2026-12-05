"""任务 32 S4：公共面列映射 / 状态归一 / 耗时原值原单位 / adapter 协议。"""

from __future__ import annotations

from fault_triage.ingest.base import (
    COLUMN_ALIASES,
    Adapter,
    ENCODING_CASCADE,
    SEMANTIC_FIELDS,
    PROVENANCE_FIELDS,
    TimeWindow,
    build_flow_record,
    diff_records,
    normalize_header,
    normalize_latency,
    normalize_status,
    normalize_ts,
    records_equal,
)
from fault_triage.models import StatusKind


def test_column_aliases_cover_three_sources():
    """中文表头 / 英文 jsonl 键 / 视图列名三来源都要映射到同一内部字段。"""
    expected = {
        "调用时间": "ts",
        "call_time": "ts",
        "timestamp": "ts",
        "接口编码": "interface_code",
        "interface_code": "interface_code",
        "方向": "direction",
        "direction": "direction",
        "状态": "status",
        "status": "status",
        "耗时": "latency",
        "耗时单位": "latency_unit",
        "raw_latency": "latency",
        "raw_unit": "latency_unit",
        "错误码": "error_code",
        "error_code": "error_code",
        "错误信息": "error_message",
        "error_message": "error_message",
        "链路ID": "trace_id",
        "trace_id": "trace_id",
        "原始报文引用": "raw_ref",
        "raw_ref": "raw_ref",
        "来源系统": "source_system",
        "source_system": "source_system",
    }
    for name, field in expected.items():
        assert COLUMN_ALIASES.get(normalize_header(name)) == field, name
    assert ENCODING_CASCADE == ("utf-8", "utf-8-sig", "gb18030", "latin-1")


def test_status_normalisation_keeps_raw_value():
    cases = {
        "200": (StatusKind.OK, 200),
        "OK": (StatusKind.OK, -1),
        "500": (StatusKind.ERROR, 500),
        "ERROR": (StatusKind.ERROR, -1),
        "TIMEOUT": (StatusKind.TIMEOUT, -1),
        "超时": (StatusKind.TIMEOUT, -1),
        "未知值": (StatusKind.ERROR, -1),
    }
    for raw, (kind, code) in cases.items():
        value, got_kind, got_code = normalize_status(raw)
        assert value == raw          # 原值保留
        assert got_kind is kind
        assert got_code == code


def test_latency_seconds_and_millis_keep_original_unit():
    assert normalize_latency("1.5", "s") == (1500, "1.5", "s")
    assert normalize_latency("86", "ms") == (86, "86", "ms")
    assert normalize_latency("3.2", "秒") == (3200, "3.2", "秒")
    assert normalize_latency("bad", "ms") == (None, "bad", "ms")
    assert normalize_latency("", "") == (None, "", "")
    # 无单位时按量级：带小数点按秒、整数按毫秒
    assert normalize_latency("0.25", "") == (250, "0.25", "s")
    assert normalize_latency("120", "") == (120, "120", "ms")


def test_build_flow_record_preserves_raw_fields():
    rec = build_flow_record(
        {
            "ts": "2026-11-19 00:12:04",
            "interface_code": " HIS-001 ",
            "direction": "IN",
            "status": "OK",
            "latency": "1.5",
            "latency_unit": "s",
            "trace_id": "tr-1",
        },
        source_line_no=7,
        source_byte_offset=42,
        source_kind="file_drop_jsonl",
        adapter="file_drop_jsonl",
        raw_text='{"status":"OK"}',
    )
    assert rec.ts == "2026-11-19T00:12:04Z"
    assert rec.interface_code == "HIS-001"
    assert rec.direction == "INBOUND"
    assert rec.raw_status == "OK"
    assert rec.raw_latency == "1.5" and rec.raw_unit == "s"
    assert rec.latency_ms == 1500
    assert rec.source_line_no == 7 and rec.source_byte_offset == 42
    assert rec.raw_sha256 and len(rec.raw_sha256) == 64
    assert normalize_ts("not-a-time") == "not-a-time"


def test_adapter_protocol_and_time_window():
    class Dummy:
        def fetch(self, window, interface_code=""):
            return []

    assert isinstance(Dummy(), Adapter)
    window = TimeWindow(start="2026-11-19T00:00:00Z", end="2026-11-19T01:00:00Z")
    assert window.contains("2026-11-19T00:12:04Z")
    assert not window.contains("2026-11-18T23:59:59Z")
    assert not window.contains("2026-11-19T01:00:01Z")
    assert TimeWindow().contains("任意时间")


def test_diff_records_reports_field_and_row():
    base = build_flow_record(
        {"ts": "2026-11-19T00:12:04Z", "interface_code": "X", "status": "200"},
        source_line_no=1, source_kind="a", adapter="a",
    )
    changed = build_flow_record(
        {"ts": "2026-11-19T00:12:04Z", "interface_code": "Y", "status": "200"},
        source_line_no=1, source_kind="b", adapter="b",
    )
    diffs = diff_records([base], [changed])
    assert any("interface_code" in d and "期望 'X'" in d and "实际 'Y'" in d for d in diffs)
    assert records_equal([base], [base])
    assert set(SEMANTIC_FIELDS).isdisjoint(PROVENANCE_FIELDS)
