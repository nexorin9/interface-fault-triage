"""任务 34 S5：xlsx 多表头 / 合并单元格 / 列名带空格换行 / 超长字段截断 / 缺列。"""

from __future__ import annotations

from openpyxl import Workbook

from fault_triage.ingest import base as ingest_base
from fault_triage.ingest.base import MAX_FIELD_CHARS
from fault_triage.ingest.file_drop import read_xlsx_flow_records

HEADERS = [
    "调用时间", "接口编码", "方向", "状态", "耗时", "耗时单位",
    "错误码", "错误信息", "链路ID", "原始报文引用", "来源系统",
]


def _workbook(path, headers, data_rows, *, merge=True):
    wb = Workbook()
    ws = wb.active
    ws.append(["ESB 医保流水导出说明"])          # 说明性表头 1
    ws.append(["统计范围 2026-11-19，来源 esb-ops"])  # 说明性表头 2
    if merge:
        ws.merge_cells("A1:B1")                # 表头区合并单元格
    spaced = [h.replace("时间", " 时间").replace("编码", "\n编码") for h in headers]
    ws.append(spaced)
    for row in data_rows:
        ws.append(row)
    wb.save(path)
    return path


def _row(**overrides):
    values = {
        "调用时间": "2026-11-19T00:12:04Z", "接口编码": "HIS-001-门诊挂号",
        "方向": "OUTBOUND", "状态": "200", "耗时": "86", "耗时单位": "ms",
        "错误码": "", "错误信息": "调用成功", "链路ID": "tr-001",
        "原始报文引用": "raw-001", "来源系统": "ESB-GW-01",
    }
    values.update(overrides)
    return [values[h] for h in HEADERS]


def test_multi_header_merged_cells_and_spaced_columns(tmp_path):
    p = _workbook(tmp_path / "flow.xlsx", HEADERS, [_row()])
    result = read_xlsx_flow_records(p)
    assert result.header_row_no == 3
    assert result.missing_columns == []
    assert len(result.records) == 1
    rec = result.records[0]
    assert rec.interface_code == "HIS-001-门诊挂号"
    assert rec.ts == "2026-11-19T00:12:04Z"
    assert rec.status == "200" and rec.latency_ms == 86
    assert rec.trace_id == "tr-001"


def test_long_field_is_truncated_and_counted(tmp_path, monkeypatch):
    # 把上限临时调小，验证截断逻辑本身（openpyxl 写盘时自己也会截到 32767）。
    monkeypatch.setattr(ingest_base, "MAX_FIELD_CHARS", 100)
    long_message = "超长错误描述" * 30
    p = _workbook(tmp_path / "long.xlsx", HEADERS, [_row(错误信息=long_message)])
    result = read_xlsx_flow_records(p)
    assert result.truncated >= 1
    assert len(result.records) == 1
    assert len(result.records[0].error_message) == 100


def test_excel_cell_limit_does_not_crash(tmp_path):
    long_message = "超长错误描述" * 6000
    p = _workbook(tmp_path / "limit.xlsx", HEADERS, [_row(错误信息=long_message)])
    result = read_xlsx_flow_records(p)
    assert len(result.records) == 1
    assert len(result.records[0].error_message) == MAX_FIELD_CHARS


def test_missing_column_is_distinguishable(tmp_path):
    headers = [h for h in HEADERS if h != "错误码"]
    row = [v for h, v in zip(HEADERS, _row()) if h != "错误码"]
    p = _workbook(tmp_path / "missing.xlsx", headers, [row], merge=False)
    result = read_xlsx_flow_records(p)
    assert "error_code" in result.missing_columns
    assert len(result.records) == 1
    assert result.records[0].error_code == ""


def test_required_missing_column_goes_to_quarantine(tmp_path):
    headers = [h for h in HEADERS if h != "状态"]
    row = [v for h, v in zip(HEADERS, _row()) if h != "状态"]
    p = _workbook(tmp_path / "no_status.xlsx", headers, [row], merge=False)
    result = read_xlsx_flow_records(p)
    assert "status" in result.missing_columns
    assert result.records == []
    assert any("missing_columns" in q.reason for q in result.quarantined)
