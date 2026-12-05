"""任务 10：决定表 CSV 行数 == 输入记录数，sha256 列可与原文库逐条对上。"""

from __future__ import annotations

import csv
from types import SimpleNamespace

from fault_triage.models import sha256_hex
from fault_triage.pack.route_table import ROUTE_TABLE_COLUMNS, export_route_table
from fault_triage.routing import route
from fault_triage.store import SqliteCcrStore

TEXTS = [
    '{"a":1,"b":2}',
    "interface_code=ESB001 status=200 latency=3ms mode=sync",
    "@@ -1 +1 @@\n-old\n+new",
    "2026-01-01 08:00:00 INFO call ok",
    "服务响应超时，请稍后重试",
]


def test_route_table_row_count_and_sha256_match_store(tmp_path):
    records = [
        SimpleNamespace(
            cache_key="sha256:" + sha256_hex(text.encode("utf-8")),
            raw_sha256=sha256_hex(text.encode("utf-8")),
            source_line_no=i + 1,
            error_message=text,
            raw_text=text,
        )
        for i, text in enumerate(TEXTS)
    ]
    decisions = [route(record) for record in records]

    csv_path = export_route_table(decisions, tmp_path / "route-table.csv")
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == ROUTE_TABLE_COLUMNS
        rows = list(reader)

    assert len(rows) == len(records) == 5
    for row, record, decision in zip(rows, records, decisions):
        assert row["record_id"] == decision.record_id
        assert int(row["source_line_no"]) == record.source_line_no
        assert row["detected_type"] == decision.detected_type
        assert row["chosen_estimator"] == decision.chosen_estimator
        assert row["reason"]
        assert row["raw_sha256"] == record.raw_sha256

    # sha256 列逐条与原文库对得上
    store = SqliteCcrStore(tmp_path / "ccr.sqlite3")
    try:
        for row, text in zip(rows, TEXTS):
            key = store.put(text.encode("utf-8"), 0)
            fetched = store.get(key)
            assert fetched is not None
            assert fetched.raw_sha256 == row["raw_sha256"]
    finally:
        store.close()
