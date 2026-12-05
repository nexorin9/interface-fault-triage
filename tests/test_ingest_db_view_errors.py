"""任务 35 S5：五类失败（连不上 / 视图改名 / 无权限 / 编码 / 超时）各有可分辨错误码。"""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError

from fault_triage.errors import IngestError
from fault_triage.ingest.base import TimeWindow
from fault_triage.ingest.db_view import DbViewAdapter, classify_db_error


def _adapter(tmp_path, **kwargs):
    return DbViewAdapter(dsn=f"sqlite:///{tmp_path / 'v.db'}", **kwargs)


def test_connect_failed(tmp_path):
    # 指向不存在的目录 → SQLite 无法打开数据库文件
    adapter = DbViewAdapter(dsn=f"sqlite:///{tmp_path / 'missing' / 'v.db'}")
    with pytest.raises(IngestError) as exc:
        adapter.fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.connect_failed"


def test_view_missing(tmp_path):
    adapter = _adapter(tmp_path, view="no_such_view")
    with pytest.raises(IngestError) as exc:
        adapter.fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.view_missing"


def test_permission_denied_via_authorizer(tmp_path):
    """用 sqlite3 authorizer 拒绝对视图的 SELECT，验证权限不足可分辨。"""
    db_path = tmp_path / "v.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE esb_call_log (ts TEXT, interface_code TEXT, status TEXT)")
    conn.commit()
    conn.close()

    def factory(dsn):
        engine = create_engine(dsn)

        @event.listens_for(engine, "connect")
        def _deny(dbapi_conn, _record):
            def authorizer(action, arg1, arg2, dbname, source):
                if arg1 == "esb_call_log" and action in (
                    sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ
                ):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            dbapi_conn.set_authorizer(authorizer)

        return engine

    adapter = DbViewAdapter(dsn=f"sqlite:///{db_path}", engine_factory=factory)
    with pytest.raises(IngestError) as exc:
        adapter.fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.permission_denied"


def test_encoding_error_from_non_utf8_cell(tmp_path, monkeypatch):
    db_path = tmp_path / "v.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE VIEW esb_call_log AS SELECT * FROM t")
    conn.execute("CREATE TABLE t (ts TEXT, interface_code TEXT, status TEXT, error_message BLOB)")
    conn.execute("INSERT INTO t VALUES ('2026-11-19T00:12:04Z','X','200',?)", (b"\xff\xfe invalid",))
    conn.commit()
    conn.close()

    adapter = DbViewAdapter(dsn=f"sqlite:///{db_path}")
    with pytest.raises(IngestError) as exc:
        adapter.fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.encoding_error"


def test_timeout_is_distinguishable(tmp_path, monkeypatch):
    adapter = _adapter(tmp_path)

    def slow_rows(*args, **kwargs):
        raise OperationalError("SELECT timed out after 1ms", {}, Exception())

    monkeypatch.setattr(adapter, "_iter_rows", slow_rows)
    with pytest.raises(IngestError) as exc:
        adapter.fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.timeout"


def test_clob_truncation_maps_to_partial(tmp_path):
    db_path = tmp_path / "v.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE VIEW esb_call_log AS SELECT * FROM t")
    conn.execute("CREATE TABLE t (ts TEXT, interface_code TEXT, status TEXT, error_message TEXT)")
    conn.execute(
        "INSERT INTO t VALUES ('2026-11-19T00:12:04Z','X','200',?)", ("x" * 4000,)
    )
    conn.commit()
    conn.close()

    adapter = DbViewAdapter(dsn=f"sqlite:///{db_path}")
    with pytest.raises(IngestError) as exc:
        adapter.fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.partial"


def test_classifier_never_returns_empty_or_generic_success():
    assert classify_db_error(RuntimeError("no such table: esb_call_log")).code == "ingest.view_missing"
    assert classify_db_error(RuntimeError("connection refused")).code == "ingest.connect_failed"
