"""任务 37 S1-S4：同一份语义数据造三形态，三条路 FlowRecord 逐字段相等。

比对口径：``SEMANTIC_FIELDS`` 逐字段严格相等；来源相关字段（原文、行号、
编码、来源标签）三形态本就不同，单独断言各自取值合法。
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3

from openpyxl import Workbook

from fault_triage.ingest import base as ingest_base
from fault_triage.ingest.base import SEMANTIC_FIELDS, TimeWindow, diff_records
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
    ["2026-11-19T00:12:04Z", "HIS-001-门诊挂号", "OUTBOUND", "200", "86", "ms", "", "调用成功", "tr-001", "raw-001", "ESB-GW-01"],
    ["2026-11-19T00:15:47Z", "HIS-001-门诊挂号", "OUTBOUND", "OK", "1.5", "s", "", "应答正常", "tr-002", "raw-002", "ESB-GW-01"],
    ["2026-11-19T00:21:38Z", "HIS-002-住院入参", "INBOUND", "ERROR", "259", "ms", "E1001", "数据库连接池耗尽", "tr-003", "raw-003", "ESB-GW-01"],
    ["2026-11-19T01:02:44Z", "HIS-003-医保结算", "OUTBOUND", "TIMEOUT", "3.2", "s", "E2002", "结算网关响应超时", "tr-004", "raw-004", "ESB-GW-01"],
]


def _build_inputs(tmp_path):
    csv_path = tmp_path / "flow.csv"
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    writer.writerows(ROWS)
    csv_path.write_bytes(buf.getvalue().encode("gb18030"))

    jsonl_path = tmp_path / "flow.jsonl"
    jsonl_path.write_text(
        "\n".join(
            json.dumps(dict(zip(JSON_KEYS, row)), ensure_ascii=False) for row in ROWS
        ) + "\n",
        encoding="utf-8",
    )

    xlsx_path = tmp_path / "flow.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["ESB 导出说明"])
    ws.append(["统计范围 2026-11-19"])
    ws.append(CSV_HEADERS)
    for row in ROWS:
        ws.append(row)
    wb.save(xlsx_path)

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
    return csv_path, jsonl_path, xlsx_path, db_path


def test_three_adapters_produce_fieldwise_equal_records(tmp_path):
    csv_path, jsonl_path, xlsx_path, db_path = _build_inputs(tmp_path)
    from_csv = read_csv_flow_records(csv_path).records
    from_jsonl = read_jsonl_flow_records(jsonl_path).records
    from_xlsx = read_xlsx_flow_records(xlsx_path).records
    from_db = DbViewAdapter(dsn=f"sqlite:///{db_path}").fetch(TimeWindow(), "")

    assert len(from_csv) == len(from_jsonl) == len(from_xlsx) == len(from_db) == 4
    assert diff_records(from_csv, from_jsonl, fields=SEMANTIC_FIELDS) == []
    assert diff_records(from_csv, from_xlsx, fields=SEMANTIC_FIELDS) == []
    assert diff_records(from_csv, from_db, fields=SEMANTIC_FIELDS) == []
    assert {r.source_kind for r in from_csv} == {"file_drop_csv"}
    assert {r.source_kind for r in from_jsonl} == {"file_drop_jsonl"}
    assert {r.source_kind for r in from_xlsx} == {"file_drop_xlsx"}
    assert {r.source_kind for r in from_db} == {"db_view"}


def test_column_mapping_change_is_reported(tmp_path):
    csv_path, jsonl_path, _, _ = _build_inputs(tmp_path)
    from_jsonl = read_jsonl_flow_records(jsonl_path).records
    baseline = read_csv_flow_records(csv_path).records
    assert diff_records(baseline, from_jsonl, fields=SEMANTIC_FIELDS) == []

    # 人为把「错误信息」错映射成 raw_ref：改列的那一路径必须报出差异字段。
    broken = dict(ingest_base.COLUMN_ALIASES)
    broken["错误信息"] = "raw_ref"
    original = ingest_base.COLUMN_ALIASES
    ingest_base.COLUMN_ALIASES = broken
    try:
        from_broken_csv = read_csv_flow_records(csv_path).records
    finally:
        ingest_base.COLUMN_ALIASES = original
    diffs = diff_records(from_jsonl, from_broken_csv, fields=SEMANTIC_FIELDS)
    assert any(".error_message" in d for d in diffs), diffs
