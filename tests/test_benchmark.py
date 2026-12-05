"""任务 48：benchmark 报告含耗时/组数/差集，同输入组数一致。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from fault_triage.benchmark import render_report, run_benchmark
from fault_triage.models import FlowRecord, StatusKind

ROOT = Path(__file__).resolve().parents[1]


def _rec(line, iface, code, fault=True):
    return FlowRecord(
        ts="2026-11-19T01:00:00Z", interface_code=iface, direction="INBOUND",
        status="ERROR" if fault else "200",
        status_kind=StatusKind.ERROR if fault else StatusKind.OK,
        status_code=500 if fault else 200, latency_ms=10,
        raw_status="ERROR" if fault else "200", raw_latency="10", raw_unit="ms",
        error_code=code if fault else "", error_message="boom" if fault else "ok",
        trace_id=f"T{line}", raw_ref="", raw_sha256=f"h{line}", source_line_no=line,
        source_byte_offset=0, source_kind="test", adapter="test", raw_text="x",
    )


@pytest.fixture
def records():
    return [
        _rec(1, "HIS-002", "E1001"), _rec(2, "HIS-002", "E1001"),
        _rec(3, "LIS-010", "E1001"), _rec(4, "HIS-004", "E3300"),
        _rec(5, "HIS-004", "OK", fault=False),
    ]


def test_benchmark_report_has_metrics(records):
    r = run_benchmark(records, label="sample")
    assert r["rows"] == 5
    assert r["product"]["groups"] == 3
    assert r["naive"]["groups"] == 2         # 朴素跨接口并组
    assert r["diff"]["missed_count"] + r["diff"]["extra_count"] > 0
    assert r["product"]["elapsed_seconds"] >= 0
    assert r["human_baseline_minutes"] == [30, 60]


def test_benchmark_is_deterministic(records):
    a = run_benchmark(records)
    b = run_benchmark(records)
    assert a["product"]["groups"] == b["product"]["groups"]
    assert a["naive"]["groups"] == b["naive"]["groups"]
    assert a["diff"]["missed_count"] == b["diff"]["missed_count"]


def test_render_report_contains_key_numbers(records):
    text = render_report([run_benchmark(records, label="sample")])
    assert "行数" in text and "本产品组数" in text
    assert "分钟" in text
    assert "sample" in text


def test_benchmark_script_writes_docs(tmp_path):
    out = tmp_path / "benchmark.md"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/benchmark.py"),
         "--input", str(ROOT / "tests/samples/esb_flow_sample.csv"),
         "--out", str(out)],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    assert out.exists()
    text = out.read_text(encoding="utf-8")
    assert "耗时" in text and "组数" in text
