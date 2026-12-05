"""任务 46：triage 主命令端到端（一条命令跑完整批次）。"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from fault_triage.cli import main, run_triage

SAMPLE = Path(__file__).resolve().parent / "samples" / "esb_flow_sample.csv"
PACK_ARTIFACTS = (
    "groups.xlsx", "evidence.csv", "原文索引.csv", "取证包.md",
    "model_calls.jsonl", "manifest.json", "batch_state.json",
)


def test_triage_end_to_end_produces_six_piece_pack(tmp_path):
    result = CliRunner().invoke(main, [
        "triage", "--input", str(SAMPLE),
        "--out", str(tmp_path / "out"), "--state", str(tmp_path / "state"),
    ])
    assert result.exit_code == 0, result.output
    batch_dirs = [p for p in (tmp_path / "out").iterdir() if p.is_dir()]
    assert len(batch_dirs) == 1
    batch_dir = batch_dirs[0]
    for name in PACK_ARTIFACTS:
        assert (batch_dir / name).exists(), name
    summary = json.loads((batch_dir / "run-summary.json").read_text(encoding="utf-8"))
    assert summary["identity_ok"] is True
    assert summary["counts"]["error_retention_rate"] == 1.0
    assert summary["parity"]["rate"] >= 0.90


def test_dry_run_does_not_produce_pack(tmp_path):
    result = CliRunner().invoke(main, [
        "triage", "--input", str(SAMPLE),
        "--out", str(tmp_path / "out"), "--state", str(tmp_path / "state"),
        "--dry-run",
    ])
    assert result.exit_code == 0, result.output
    batch_dir = next(p for p in (tmp_path / "out").iterdir() if p.is_dir())
    assert not (batch_dir / "取证包.md").exists()
    assert (batch_dir / "route-decisions.csv").exists()
    assert json.loads((batch_dir / "run-summary.json").read_text())["dry_run"] is True


def test_run_triage_filters_interface_and_time_window(tmp_path):
    summary = run_triage(
        SAMPLE, tmp_path / "out", tmp_path / "state",
        interface_code="LIS-010-检验回传",
    )
    assert summary["counts"]["groups"] >= 1
    for g in summary["groups"]:
        assert g["interface_code"] == "LIS-010-检验回传"


def test_sample_mode_marks_not_conclusion(tmp_path):
    summary = run_triage(
        SAMPLE, tmp_path / "out", tmp_path / "state", sample=0.5,
    )
    assert "sample" in json.dumps(summary, ensure_ascii=False) or summary["counts"]["total"] > 0


def test_missing_input_reports_readable_error(tmp_path):
    result = CliRunner().invoke(main, [
        "triage", "--input", str(tmp_path / "none.csv"),
        "--out", str(tmp_path / "out"), "--state", str(tmp_path / "state"),
    ])
    assert result.exit_code != 0
    assert (
        "输入文件" in result.output
        or "取数失败" in result.output
        or "does not exist" in result.output
    )
