"""任务 35 S4：本地 SQLite 只读视图替身产出与文件投递路逐字段相等的 FlowRecord。"""

from __future__ import annotations

import csv
import io
import sqlite3

from fault_triage.ingest.base import SEMANTIC_FIELDS, TimeWindow, diff_records
from fault_triage.ingest.db_view import DbViewAdapter
from fault_triage.ingest.file_drop import read_csv_flow_records

COLUMNS = [
    "ts", "interface_code", "direction", "status", "latency", "latency_unit",
    "error_code", "error_message", "trace_id", "raw_ref", "source_system",
]
CSV_HEADERS = [
    "调用时间", "接口编码", "方向", "状态", "耗时", "耗时单位",
    "错误码", "错误信息", "链路ID", "原始报文引用", "来源系统",
]
ROWS = [
    ["2026-11-19T00:12:04Z", "HIS-001-门诊挂号", "OUTBOUND", "200", "86", "ms", "", "调用成功", "tr-001", "raw-001", "ESB-GW-01"],
    ["2026-11-19T00:15:47Z", "HIS-001-门诊挂号", "OUTBOUND", "OK", "1.5", "s", "", "应答正常", "tr-002", "raw-002", "ESB-GW-01"],
    ["2026-11-19T00:21:38Z", "HIS-002-住院入参", "INBOUND", "ERROR", "259", "ms", "E1001", "数据库连接池耗尽", "tr-003", "raw-003", "ESB-GW-01"],
    ["2026-11-19T01:02:44Z", "HIS-003-医保结算", "OUTBOUND", "TIMEOUT", "3.2", "s", "E2002", "结算网关响应超时", "tr-004", "raw-004", "ESB-GW-01"],
]


def _sqlite_view(path):
    conn = sqlite3.connect(path)
    conn.execute(f"CREATE TABLE esb_call_log_src ({', '.join(c + ' TEXT' for c in COLUMNS)})")
    conn.executemany(
        f"INSERT INTO esb_call_log_src ({', '.join(COLUMNS)}) VALUES ({', '.join('?' for _ in COLUMNS)})",
        ROWS,
    )
    conn.execute("CREATE VIEW esb_call_log AS SELECT * FROM esb_call_log_src")
    conn.commit()
    conn.close()


def _csv_file(path):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    writer.writerows(ROWS)
    path.write_bytes(("\n" + buf.getvalue()).encode("gb18030"))


def test_db_view_records_equal_file_drop_records(tmp_path):
    db_path = tmp_path / "his.db"
    csv_path = tmp_path / "flow.csv"
    _sqlite_view(db_path)
    _csv_file(csv_path)

    adapter = DbViewAdapter(dsn=f"sqlite:///{db_path}")
    from_db = adapter.fetch(TimeWindow(), "")
    from_file = read_csv_flow_records(csv_path).records

    assert len(from_db) == len(from_file) == 4
    assert diff_records(from_file, from_db, fields=SEMANTIC_FIELDS) == []
    assert all(r.source_kind == "db_view" and r.adapter == "db_view" for r in from_db)
    assert [r.source_line_no for r in from_db] == [1, 2, 3, 4]  # 结果序号兜底


def test_db_view_filters_by_window_and_interface(tmp_path):
    db_path = tmp_path / "his.db"
    _sqlite_view(db_path)
    adapter = DbViewAdapter(dsn=f"sqlite:///{db_path}")
    assert len(adapter.fetch(TimeWindow(), "HIS-001-门诊挂号")) == 2
    assert len(adapter.fetch(TimeWindow(start="2026-11-19T01:00:00Z"), "")) == 1


def test_db_view_never_returns_empty_set_on_missing_object(tmp_path):
    db_path = tmp_path / "his.db"
    _sqlite_view(db_path)
    from fault_triage.errors import IngestError

    adapter = DbViewAdapter(dsn=f"sqlite:///{db_path}", view="esb_call_log_renamed")
    try:
        adapter.fetch(TimeWindow(), "")
    except IngestError as exc:
        assert exc.code == "ingest.view_missing"
    else:
        raise AssertionError("视图改名必须抛可分辨错误，不得返回空集冒充成功")
