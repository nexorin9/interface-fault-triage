"""任务 33 S5：jsonl 记录携带 source_kind=file_drop_jsonl 与 adapter 名。"""

from __future__ import annotations

import json

from fault_triage.ingest.file_drop import FileDropAdapter, read_jsonl_flow_records


def test_source_kind_and_adapter_are_recorded(tmp_path):
    p = tmp_path / "flow.jsonl"
    p.write_text(
        json.dumps(
            {"call_time": "2026-11-19T00:12:04Z", "interface_code": "X", "status": "200"},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    result = read_jsonl_flow_records(p)
    assert result.source_kind == "file_drop_jsonl"
    assert result.adapter == "file_drop_jsonl"
    for rec in result.records:
        assert rec.source_kind == "file_drop_jsonl"
        assert rec.adapter == "file_drop_jsonl"


def test_file_drop_adapter_fetch_uses_same_protocol(tmp_path):
    p = tmp_path / "flow.jsonl"
    p.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in [
                {"call_time": "2026-11-19T00:12:04Z", "interface_code": "X", "status": "200"},
                {"call_time": "2026-11-19T00:13:04Z", "interface_code": "Y", "status": "200"},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    from fault_triage.ingest.base import TimeWindow

    adapter = FileDropAdapter(p)
    assert len(adapter.fetch(TimeWindow(), "")) == 2
    assert len(adapter.fetch(TimeWindow(), "X")) == 1
