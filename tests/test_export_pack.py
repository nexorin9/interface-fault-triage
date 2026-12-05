"""任务 43：取证包其余四件套 + 出包编排。"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from fault_triage.models import EvidenceRef, FlowRecord, GroupState, RootCauseGroup, StatusKind
from fault_triage.pack.evidence_pack import (
    EVIDENCE_HEADERS,
    export_evidence_csv,
    export_evidence_pack,
    export_model_calls,
    export_pack_md,
    export_raw_index,
)


def _records() -> list[FlowRecord]:
    out = []
    for i, (code, message) in enumerate(
        [("IF-A", "数据库连接超时"), ("IF-A", "数据库连接超时"), ("IF-B", "回传字段缺失")], start=10
    ):
        raw = f"row-{i},{code},{message}".encode("utf-8")
        out.append(FlowRecord(
            ts="2026-11-19T01:00:00Z", interface_code=code, direction="OUTBOUND",
            status="500", status_kind=StatusKind.ERROR, status_code=500, latency_ms=20,
            raw_status="500", raw_latency="20", raw_unit="ms", error_code="E1001",
            error_message=message, trace_id=f"tr-{i}", raw_ref="sample.csv",
            raw_sha256=hashlib.sha256(raw).hexdigest(), source_line_no=i,
            source_byte_offset=i * 8, source_kind="file_drop_csv", adapter="csv",
            raw_text=raw.decode("utf-8"),
        ))
    return out


def _groups(records) -> list[RootCauseGroup]:
    by_code = {"IF-A": [], "IF-B": []}
    for rec in records:
        by_code[rec.interface_code].append(rec)
    groups = []
    for idx, (code, rows) in enumerate(sorted(by_code.items()), start=1):
        group = RootCauseGroup(
            group_id=f"G{idx:03d}", interface_code=code, error_code="E1001",
            group_fp=f"fp-{idx}", state=GroupState.TICKET_OPENED,
            window_start="2026-11-19T00:00:00Z", window_end="2026-11-19T08:00:00Z",
            attribution_draft="疑似参数校验缺陷", idempotency_key=f"key-{idx}",
        )
        for rec in rows:
            group.evidence_refs.append(EvidenceRef(
                rec.trace_id, rec.source_line_no, rec.source_byte_offset,
                rec.cache_key, rec.raw_sha256,
            ))
        groups.append(group)
    return groups


def _read_csv(path: Path):
    return list(csv.reader(path.open(encoding="utf-8-sig")))


def test_evidence_csv_count_matches_source_records(tmp_path):
    records = _records()
    groups = _groups(records)
    path = export_evidence_csv(groups, tmp_path / "evidence.csv", records=records)

    rows = _read_csv(path)
    assert tuple(rows[0]) == EVIDENCE_HEADERS
    assert len(rows) - 1 == len(records)
    assert {row[1] for row in rows[1:]} == {rec.trace_id for rec in records}
    assert all(row[8].startswith("sha256:") for row in rows[1:])
    assert all(row[4] == "500" for row in rows[1:])  # status 原值保留


def test_raw_index_has_retrieve_command(tmp_path):
    records = _records()
    groups = _groups(records)
    path = export_raw_index(groups, tmp_path / "原文索引.csv")

    rows = _read_csv(path)
    assert rows[0][0] == "组号" and "cache_key" in rows[0] and "raw_sha256" in rows[0]
    assert len(rows) - 1 == len(records)
    for row in rows[1:]:
        assert "fault-triage retrieve --cache-key sha256:" in row[5]
        assert len(row[4]) == 64


def test_pack_md_has_five_sections_and_header(tmp_path):
    records = _records()
    groups = _groups(records)
    path = export_pack_md(
        "B-20261119", "2026-11-19T00:00:00Z", "2026-11-19T08:00:00Z",
        groups, tmp_path / "取证包.md",
        command="fault-triage triage --input sample.csv --out out/",
        stats={"total": 10, "kept": 5, "offloaded": 3, "quarantined": 2, "groups": 2},
        records=records,
    )
    text = path.read_text(encoding="utf-8")

    assert "B-20261119" in text and "2026-11-19T00:00:00Z" in text
    assert "fault-triage triage --input sample.csv --out out/" in text
    for section in ("## 根因组表", "## 证据行", "## 原文索引", "## 归因草稿", "## 压缩比统计"):
        assert section in text
    assert "压缩比" in text and "疑似参数校验缺陷" in text


def test_model_calls_jsonl_each_line_has_verdict(tmp_path):
    path = export_model_calls(
        [
            {"model": "m1", "verdict": "same_root_cause", "prompt_sha256": "abc"},
            {"model": "m1", "verdict": "undecidable"},
        ],
        tmp_path / "model_calls.jsonl",
    )
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    for line in lines:
        assert "verdict" in line
        assert {"model", "request_id", "prompt_sha256", "prompt_tokens", "completion_tokens", "latency_ms", "verdict"} <= set(line)


def test_full_pack_and_manifest_sha256(tmp_path):
    records = _records()
    groups = _groups(records)
    input_file = tmp_path / "sample.csv"
    input_file.write_text("trace_id,status\ntr-10,500\n", encoding="utf-8")
    batch_dir = tmp_path / "out" / "B-20261119"
    produced = export_evidence_pack(
        batch_dir,
        batch_id="B-20261119",
        groups=groups,
        records=records,
        model_calls=[{"model": "m", "verdict": "same_root_cause", "prompt_sha256": "p"}],
        inputs=[input_file],
        input_lines=3,
        window_start="S", window_end="E",
    )

    for name in ("groups.xlsx", "evidence.csv", "原文索引.csv", "取证包.md",
                 "model_calls.jsonl", "manifest.json", "batch_state.json"):
        assert (batch_dir / name).is_file(), name

    manifest = json.loads((batch_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["batch_id"] == "B-20261119"
    assert manifest["input_lines"] == 3
    for artifact in manifest["artifacts"]:
        assert hashlib.sha256((batch_dir / artifact["name"]).read_bytes()).hexdigest() == artifact["sha256"]
    assert produced["evidence.csv"] == batch_dir / "evidence.csv"
    assert manifest["inputs"][0]["sha256"] == hashlib.sha256(input_file.read_bytes()).hexdigest()

    state = json.loads((batch_dir / "batch_state.json").read_text(encoding="utf-8"))
    assert {row["group_id"] for row in state["groups"]} == {g.group_id for g in groups}
    assert all(row["idempotency_key"] for row in state["groups"])
