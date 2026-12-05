"""任务 33 S4：jsonl 逐行解析 / 末行截断隔离 / 缺字段与类型漂移不崩溃。"""

from __future__ import annotations

import json

from fault_triage.models import StatusKind
from fault_triage.ingest.file_drop import read_jsonl_flow_records


def _row(**overrides):
    row = {
        "call_time": "2026-11-19T00:12:04Z",
        "interface_code": "HIS-001-门诊挂号",
        "direction": "OUTBOUND",
        "status": "200",
        "raw_latency": "86",
        "raw_unit": "ms",
        "error_code": "",
        "error_message": "调用成功",
        "trace_id": "tr-001",
        "raw_ref": "raw-001",
    }
    row.update(overrides)
    return row


def test_normal_jsonl_lines_and_contiguous_line_numbers(tmp_path):
    rows = [
        _row(trace_id="tr-001"),
        _row(trace_id="tr-002", status="ERROR", raw_latency="1.5", raw_unit="s", error_code="E1"),
        _row(trace_id="tr-003", status="TIMEOUT"),
    ]
    p = tmp_path / "flow.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    result = read_jsonl_flow_records(p)
    assert [r.source_line_no for r in result.records] == [1, 2, 3]
    assert [r.trace_id for r in result.records] == ["tr-001", "tr-002", "tr-003"]
    assert result.records[1].status_kind is StatusKind.ERROR
    assert result.records[1].latency_ms == 1500  # 1.5 s
    assert result.records[2].status_kind is StatusKind.TIMEOUT
    assert result.identity_ok


def test_truncated_last_line_goes_to_quarantine(tmp_path):
    p = tmp_path / "flow.jsonl"
    good = json.dumps(_row(), ensure_ascii=False)
    p.write_text(good + "\n" + '{"call_time":"2026-11-19T00:13:00Z","interface_code":"HIS"' , encoding="utf-8")

    result = read_jsonl_flow_records(p)
    assert len(result.records) == 1
    assert len(result.quarantined) == 1
    assert "truncated" in result.quarantined[0].reason
    assert result.quarantined[0].source_line_no == 2
    assert result.total == 2


def test_missing_fields_and_type_drift_survive(tmp_path):
    p = tmp_path / "flow.jsonl"
    rows = [
        {"call_time": "2026-11-19T00:12:04Z", "interface_code": "X", "status": "200"},  # 缺 trace_id / latency
        _row(trace_id="tr-2", raw_latency={"bad": "type"}, raw_unit="ms"),              # 类型漂移
        _row(trace_id="tr-3", raw_latency=None, raw_unit="s"),
    ]
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    result = read_jsonl_flow_records(p)
    assert len(result.records) == 3
    assert result.records[0].trace_id == ""
    assert result.records[0].latency_ms is None
    assert result.records[1].raw_latency == '{"bad":"type"}'
    assert any("latency_type_drift" in a for a in result.anomalies)
    assert result.identity_ok


def test_blank_lines_are_counted_but_not_records(tmp_path):
    p = tmp_path / "flow.jsonl"
    p.write_text("\n" + json.dumps(_row(), ensure_ascii=False) + "\n\n", encoding="utf-8")
    result = read_jsonl_flow_records(p)
    assert result.blank_lines >= 2  # 首空行 + 末尾换行产生的空行
    assert len(result.records) == 1
