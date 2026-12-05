"""任务 37 S5：raw_status / raw_latency / raw_unit 三路原值一致。"""

from __future__ import annotations

import csv
import io
import json
import sqlite3

from openpyxl import Workbook

from fault_triage.ingest.base import TimeWindow
from fault_triage.ingest.db_view import DbViewAdapter
from fault_triage.ingest.file_drop import (
    read_csv_flow_records,
    read_jsonl_flow_records,
    read_xlsx_flow_records,
)

CSV_HEADERS = [
    "调用时间", "接口编码", "方向", "状态", "耗时", "耗时单位",
    "错误码", "错误信息", "链路ID", "原始报文引用", "来源系统",
]
JSON_KEYS = [
    "call_time", "interface_code", "direction", "status", "raw_latency", "raw_unit",
    "error_code", "error_message", "trace_id", "raw_ref", "source_system",
]
DB_COLUMNS = [
    "ts", "interface_code", "direction", "status", "latency", "latency_unit",
    "error_code", "error_message", "trace_id", "raw_ref", "source_system",
]
ROWS = [
    ["2026-11-19T00:12:04Z", "HIS-001-门诊挂号", "OUTBOUND", "200", "86", "ms", "", "调用成功", "tr-001", "raw-001", "ESB"],
    ["2026-11-19T00:15:47Z", "HIS-001-门诊挂号", "OUTBOUND", "OK", "1.5", "s", "", "应答正常", "tr-002", "raw-002", "ESB"],
    ["2026-11-19T00:21:38Z", "HIS-002-住院入参", "INBOUND", "ERROR", "259", "ms", "E1001", "数据库连接池耗尽", "tr-003", "raw-003", "ESB"],
]


def test_raw_fields_are_identical_across_three_paths(tmp_path):
    csv_path = tmp_path / "flow.csv"
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    writer.writerows(ROWS)
    csv_path.write_bytes(buf.getvalue().encode("gb18030"))

    jsonl_path = tmp_path / "flow.jsonl"
    jsonl_path.write_text(
        "\n".join(json.dumps(dict(zip(JSON_KEYS, r)), ensure_ascii=False) for r in ROWS) + "\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "his.db"
    conn = sqlite3.connect(db_path)
    conn.execute(f"CREATE TABLE t ({', '.join(c + ' TEXT' for c in DB_COLUMNS)})")
    conn.executemany(
        f"INSERT INTO t ({', '.join(DB_COLUMNS)}) VALUES ({', '.join('?' for _ in DB_COLUMNS)})",
        ROWS,
    )
    conn.execute("CREATE VIEW esb_call_log AS SELECT * FROM t")
    conn.commit()
    conn.close()

    a = read_csv_flow_records(csv_path).records
    b = read_jsonl_flow_records(jsonl_path).records
    c = DbViewAdapter(dsn=f"sqlite:///{db_path}").fetch(TimeWindow(), "")

    for left, right in ((a, b), (a, c)):
        assert [x.raw_status for x in left] == [x.raw_status for x in right]
        assert [x.raw_latency for x in left] == [x.raw_latency for x in right]
        assert [x.raw_unit for x in left] == [x.raw_unit for x in right]
        assert [x.latency_ms for x in left] == [x.latency_ms for x in right]

    # 秒 / 毫秒混用的原值没有被归一覆盖
    assert [x.raw_unit for x in a] == ["ms", "s", "ms"]
    assert [x.raw_latency for x in a] == ["86", "1.5", "259"]
    assert [x.latency_ms for x in a] == [86, 1500, 259]


def test_xlsx_keeps_same_raw_values(tmp_path):
    xlsx_path = tmp_path / "flow.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["ESB 导出说明"])
    ws.append(["统计范围"])
    ws.append(CSV_HEADERS)
    for row in ROWS:
        ws.append(row)
    wb.save(xlsx_path)
    from_xlsx = read_xlsx_flow_records(xlsx_path).records
    assert [x.raw_unit for x in from_xlsx] == ["ms", "s", "ms"]
    assert [x.raw_latency for x in from_xlsx] == ["86", "1.5", "259"]
