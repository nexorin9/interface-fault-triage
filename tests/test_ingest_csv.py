"""任务 34 S4：csv 按列名不按列序 / GB18030 + BOM / 缺列可分辨。"""

from __future__ import annotations

import csv
import io

from fault_triage.models import StatusKind
from fault_triage.ingest.file_drop import read_csv_flow_records

HEADERS = [
    "调用时间", "接口编码", "方向", "状态", "耗时", "耗时单位",
    "错误码", "错误信息", "链路ID", "原始报文引用", "来源系统",
]


def _csv_bytes(headers, rows, encoding="gb18030"):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["ESB 每日流水导出说明", "", "", "", "", "", "", "", "", "", ""])
    writer.writerow(["统计范围 2026-11-19 00:00 至 08:00", "", "", "", "", "", "", "", "", "", ""])
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return ("\n" + buf.getvalue()).encode(encoding)  # 前置空行验证表头探测


def test_column_order_does_not_matter_and_gb18030_reads(tmp_path):
    shuffled = ["错误码", "状态", "调用时间", "接口编码", "耗时", "耗时单位",
                "链路ID", "错误信息", "方向", "原始报文引用", "来源系统"]
    values = {
        "调用时间": "2026-11-19T00:12:04Z", "接口编码": "HIS-001-门诊挂号",
        "方向": "OUTBOUND", "状态": "200", "耗时": "86", "耗时单位": "ms",
        "错误码": "", "错误信息": "调用成功", "链路ID": "tr-001",
        "原始报文引用": "raw-001", "来源系统": "ESB-GW-01",
    }
    p = tmp_path / "flow.csv"
    p.write_bytes(_csv_bytes(shuffled, [[values[h] for h in shuffled]]))

    result = read_csv_flow_records(p)
    assert result.encoding == "gb18030"
    assert result.missing_columns == []
    assert result.header_row_no == 4  # 前置空行 + 两行说明 + 表头
    assert len(result.records) == 1
    rec = result.records[0]
    assert rec.interface_code == "HIS-001-门诊挂号"
    assert rec.ts == "2026-11-19T00:12:04Z"
    assert rec.status_kind is StatusKind.OK
    assert rec.latency_ms == 86 and rec.raw_unit == "ms"
    assert rec.trace_id == "tr-001"


def test_utf8_bom_is_honoured(tmp_path):
    p = tmp_path / "bom.csv"
    rows = ["2026-11-19T00:12:04Z", "X", "OUTBOUND", "OK", "1.5", "s", "", "成功", "t1", "r1", "ESB"]
    p.write_bytes(b"\xef\xbb\xbf" + _csv_bytes(HEADERS, [rows], encoding="utf-8"))
    result = read_csv_flow_records(p)
    assert result.encoding == "utf-8-sig"
    assert len(result.records) == 1
    assert result.records[0].latency_ms == 1500


def test_missing_optional_column_is_distinguishable_but_continues(tmp_path):
    headers = [h for h in HEADERS if h != "错误码"]
    rows = ["2026-11-19T00:12:04Z", "X", "OUTBOUND", "ERROR", "259", "ms", "失败", "t1", "r1", "ESB"]
    p = tmp_path / "no_code.csv"
    p.write_bytes(_csv_bytes(headers, [rows]))
    result = read_csv_flow_records(p)
    assert "error_code" in result.missing_columns
    assert len(result.records) == 1          # 部分成功：其余列照常入站
    assert result.records[0].error_code == ""
    assert result.records[0].status_kind is StatusKind.ERROR


def test_missing_required_column_quarantines_rows(tmp_path):
    headers = [h for h in HEADERS if h != "状态"]
    rows = ["2026-11-19T00:12:04Z", "X", "OUTBOUND", "86", "ms", "", "成功", "t1", "r1", "ESB"]
    p = tmp_path / "no_status.csv"
    p.write_bytes(_csv_bytes(headers, [rows]))
    result = read_csv_flow_records(p)
    assert "status" in result.missing_columns
    assert result.records == []
    assert len(result.quarantined) == 1
    assert "missing_columns" in result.quarantined[0].reason
