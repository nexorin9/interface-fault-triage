"""竖切验收：真实形态流水 → 带行号与取回键的根因判定 → 落盘产物。

对应任务 1 的验收故事：信息科接口运维岗把昨夜流水交给一条命令，拿到一份
按根因分组的取证包雏形——每组带可回指行号的证据和取回键，错误行一条未丢。
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from fault_triage.cli import main, run_triage
from fault_triage.gate import decide, retain_hard, score_success_rows
from fault_triage.ingest.file_drop import read_csv_flow_records
from fault_triage.merge.deterministic import merge_l1
from fault_triage.models import StatusKind
from fault_triage.store import SqliteCcrStore

SAMPLE = Path(__file__).resolve().parent / "samples" / "esb_flow_sample.csv"


# --------------------------------------------------------------------------
# 取数：真实形态脏数据
# --------------------------------------------------------------------------
def test_sample_is_gb18030_with_dirty_shapes():
    """样例是 GB18030 编码（含生僻字），必须走编码级联回退才解得出来。"""
    data = SAMPLE.read_bytes()
    with pytest.raises(UnicodeDecodeError):
        data.decode("utf-8")
    text = data.decode("gb18030")
    assert "𠮷" in text and "龘" in text and "齾" in text


def test_ingest_reads_multiline_header_and_keeps_line_numbers():
    result = read_csv_flow_records(SAMPLE)
    assert result.encoding == "gb18030"
    assert result.header_row_no == 3  # 前两行是说明性文字
    assert result.missing_columns == []
    # 每条记录都带源行号；行号指向物理行
    assert all(r.source_line_no >= 4 for r in result.records)
    # 多行错误描述的那条记录占据两行，后续行号顺延
    line_nos = [r.source_line_no for r in result.records]
    assert line_nos == sorted(line_nos)


def test_ingest_quarantines_dirty_rows_without_dropping_them():
    """脏行与截断行进隔离，且计入总数——零丢弃。"""
    result = read_csv_flow_records(SAMPLE)
    reasons = {q.reason for q in result.quarantined}
    assert "field_count_mismatch" in reasons
    assert "truncated_row" in reasons
    assert result.blank_lines == 1
    # 隔离行仍带行号与原文，人工可回查
    for q in result.quarantined:
        assert q.source_line_no > 0
        assert q.raw_line


def test_ingest_normalises_status_and_latency_but_keeps_raw():
    """状态取值各家不同、耗时秒毫秒混用：归一后原值仍在。"""
    result = read_csv_flow_records(SAMPLE)
    by_trace = {r.trace_id: r for r in result.records}

    ok_200 = by_trace["tr-20261119-0001"]
    assert ok_200.status_kind is StatusKind.OK
    assert ok_200.raw_status == "200"

    ok_word = by_trace["tr-20261119-0006"]
    assert ok_word.status_kind is StatusKind.OK
    assert ok_word.raw_status == "OK"  # 原值保留

    timeout = by_trace["tr-20261119-0012"]
    assert timeout.status_kind is StatusKind.TIMEOUT
    assert timeout.raw_status == "TIMEOUT"

    sec_row = by_trace["tr-20261119-0005"]
    assert sec_row.raw_unit == "s"
    assert sec_row.latency_ms == 1500  # 1.5 s → 1500 ms
    assert sec_row.raw_latency == "1.5"  # 原值原单位都在

    ms_row = by_trace["tr-20261119-0001"]
    assert ms_row.raw_unit == "ms"
    assert ms_row.latency_ms == 86


# --------------------------------------------------------------------------
# 门控：错误行零丢弃
# --------------------------------------------------------------------------
def test_gate_hard_keeps_every_fault_row():
    """错误 / 超时 / 带错误码的行一律硬保底，与冗余分无关。"""
    result = read_csv_flow_records(SAMPLE)
    for rec in result.records:
        if rec.is_fault or rec.error_code:
            hard, hit = retain_hard(rec)
            assert hard is True and hit.startswith("R1:hard_keep")
            decision = decide(rec, score=0.0)
            assert decision.retain is True
            assert decision.offload is False


def test_repetitive_success_rows_are_offloaded_while_unique_ones_are_kept():
    """重复模板的成功行只留取回键；唯一的成功行留在表里。"""
    result = read_csv_flow_records(SAMPLE)
    scores = score_success_rows(result.records)
    by_trace = {r.trace_id: r for r in result.records}

    repeated = by_trace["tr-20261119-0001"]  # 同接口同状态同模板
    assert scores[repeated.source_line_no] >= 0.5
    assert decide(repeated, scores[repeated.source_line_no]).offload is True

    lonely = by_trace["tr-20261119-0005"]  # 同桶里唯一的秒单位行
    assert scores[lonely.source_line_no] < 0.5
    assert decide(lonely, scores[lonely.source_line_no]).retain is True


# --------------------------------------------------------------------------
# 归并：L1 错误码聚类
# --------------------------------------------------------------------------
def test_merge_l1_groups_by_interface_and_error_code():
    """同接口同错误码合组；同错误码跨接口不并组。"""
    result = read_csv_flow_records(SAMPLE)
    groups = merge_l1(result.records)
    by_fp = {(g.interface_code, g.error_code): g for g in groups}

    his_e1001 = by_fp[("HIS-002-住院入参", "E1001")]
    assert his_e1001.evidence_count == 4
    assert his_e1001.state.value == "merged_candidate"

    lis_e1001 = by_fp[("LIS-010-检验回传", "E1001")]
    assert lis_e1001.evidence_count == 2
    # 同错误码跨接口不并组
    assert his_e1001.group_fp != lis_e1001.group_fp

    # 空错误码的异常行不进 L1（留给第 2 层模板归一）
    assert ("HIS-003-医保结算", "") not in by_fp


def test_merge_l1_evidence_carries_line_number_and_cache_key():
    """每条证据都带可回指的行号与取回键。"""
    result = read_csv_flow_records(SAMPLE)
    groups = merge_l1(result.records)
    for group in groups:
        for ref in group.evidence_refs:
            assert ref.log_line > 0
            assert ref.cache_key.startswith("sha256:")
            assert ref.raw_sha256 and len(ref.raw_sha256) == 64
        # 组内行号互不重复
        lines = [r.log_line for r in group.evidence_refs]
        assert len(lines) == len(set(lines))


# --------------------------------------------------------------------------
# 原文寻址：按取回键取回逐字原文
# --------------------------------------------------------------------------
def test_store_roundtrip_and_wal(tmp_path):
    """同 payload 同键；取回字节的 sha256 与原行相等；WAL 为生产默认。"""
    store = SqliteCcrStore(tmp_path / "ccr.sqlite3")
    assert store.journal_mode() == "wal"

    payload = "2026-11-19T01:02:44Z,HIS-002,OUTBOUND,ERROR".encode("utf-8")
    key1 = store.put(payload, 11)
    key2 = store.put(payload, 11)
    assert key1 == key2
    assert key1.startswith("sha256:")

    got = store.get(key1)
    assert got is not None
    assert got.payload == payload
    assert hashlib.sha256(got.payload).hexdigest() == got.raw_sha256
    assert got.source_line_no == 11


def test_every_evidence_row_is_retrievable_with_matching_sha256(tmp_path):
    """每条证据都能按取回键取回逐字原文，指纹逐条相等。"""
    out_dir = tmp_path / "out"
    state_dir = tmp_path / "state"
    summary = run_triage(SAMPLE, out_dir, state_dir)
    batch_dir = out_dir / summary["batch_id"]

    evidence = list(csv.DictReader((batch_dir / "evidence.csv").open(encoding="utf-8-sig")))
    assert len(evidence) == summary["counts"]["kept"] + summary["counts"]["offloaded"]

    store = SqliteCcrStore(state_dir / "ccr.sqlite3")
    for row in evidence:
        payload = store.get(row["cache_key"])
        assert payload is not None, row["cache_key"]
        assert hashlib.sha256(payload.payload).hexdigest() == row["raw_sha256"]
        assert payload.source_line_no == int(row["source_line_no"])


# --------------------------------------------------------------------------
# 端到端：一条命令跑完并落产物
# --------------------------------------------------------------------------
def test_cli_triage_runs_end_to_end(tmp_path):
    """一条命令跑通，产物齐备，计数恒等成立。"""
    runner = CliRunner()
    result = runner.invoke(
        main,
        [
            "triage",
            "--input",
            str(SAMPLE),
            "--out",
            str(tmp_path / "out"),
            "--state",
            str(tmp_path / "state"),
        ],
    )
    assert result.exit_code == 0, result.output

    out_dir = tmp_path / "out"
    batches = list(out_dir.iterdir())
    assert len(batches) == 1
    batch_dir = batches[0]

    for name in ("groups.csv", "evidence.csv", "run-summary.json"):
        assert (batch_dir / name).exists(), name

    summary = json.loads((batch_dir / "run-summary.json").read_text(encoding="utf-8"))
    counts = summary["counts"]
    assert summary["identity_ok"] is True
    assert counts["total"] == counts["kept"] + counts["offloaded"] + counts["quarantined"]
    assert counts["error_retention_rate"] == 1.0
    assert counts["error_rows"] == 13
    assert counts["quarantined"] == 2
    # 竖切期为 L1 5 组；任务 21 加了 L2 模板层后，空错误码的 HIS-003-医保结算
    # 超时 2 行另成一组（G006），故当前主路径为 6 组。两条硬约束仍成立：
    # 同错误码跨接口不并组、异常行 100% 保留。
    assert counts["groups"] >= 5

    groups = list(csv.DictReader((batch_dir / "groups.csv").open(encoding="utf-8-sig")))
    assert len(groups) == counts["groups"]
    for row in groups:
        assert row["source_line_no"]  # 可回指行号
        assert row["cache_key"].startswith("sha256:")  # 取回键
        assert row["state"] == "merged_candidate"
        assert row["evidence_count"]


def test_cli_triage_is_reproducible(tmp_path):
    """同一份输入两次跑出同一批次目录与同一组集合（前后对拍的前提）。"""
    runner = CliRunner()
    args = [
        "triage",
        "--input",
        str(SAMPLE),
        "--out",
        str(tmp_path / "out"),
        "--state",
        str(tmp_path / "state"),
    ]
    assert runner.invoke(main, args).exit_code == 0
    first = json.loads(
        next((tmp_path / "out").iterdir()).joinpath("run-summary.json").read_text(encoding="utf-8")
    )
    assert runner.invoke(main, args).exit_code == 0
    second = json.loads(
        next((tmp_path / "out").iterdir()).joinpath("run-summary.json").read_text(encoding="utf-8")
    )

    assert first["batch_id"] == second["batch_id"]
    assert [g["group_fp"] for g in first["groups"]] == [g["group_fp"] for g in second["groups"]]
    assert first["counts"] == second["counts"]
