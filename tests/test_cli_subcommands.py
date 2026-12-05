"""任务 47：六个子命令均可用，--help 列出全部；doctor 不打印凭据明文。"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from fault_triage.cli import main, run_triage

SAMPLE = Path(__file__).resolve().parent / "samples" / "esb_flow_sample.csv"


def _run_batch(tmp_path):
    run_triage(SAMPLE, tmp_path / "out", tmp_path / "state")
    return next(p for p in (tmp_path / "out").iterdir() if p.is_dir())


def test_help_lists_six_subcommands():
    result = CliRunner().invoke(main, ["--help"])
    assert result.exit_code == 0
    for name in ("triage", "retrieve", "stats", "replay", "verify", "doctor"):
        assert name in result.output


def test_retrieve_returns_matching_sha256(tmp_path):
    batch = _run_batch(tmp_path)
    from fault_triage.store import SqliteCcrStore
    store = SqliteCcrStore(tmp_path / "state" / "ccr.sqlite3")
    first = store.get("sha256:" + "0" * 64)
    store.close()
    # 从证据表取一个真实取回键
    import csv
    with (batch / "evidence.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    key = rows[0]["cache_key"]
    result = CliRunner().invoke(main, [
        "retrieve", "--cache-key", key, "--state", str(tmp_path / "state"),
    ])
    assert result.exit_code == 0, result.output
    assert rows[0]["raw_sha256"] in result.output


def test_stats_outputs_summary(tmp_path):
    batch = _run_batch(tmp_path)
    result = CliRunner().invoke(main, ["stats", "--batch", batch.name, "--out", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert "counts" in data and "groups" in data["counts"]


def test_verify_subcommand(tmp_path):
    batch = _run_batch(tmp_path)
    result = CliRunner().invoke(main, ["verify", "--batch", batch.name, "--out", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    assert "一致率" in result.output
    assert (batch / "parity-report.md").exists()


def test_replay_subcommand(tmp_path):
    batch = _run_batch(tmp_path)
    result = CliRunner().invoke(main, [
        "replay", "--batch", batch.name, "--out", str(tmp_path / "out"), "--verify",
    ])
    assert result.exit_code == 0, result.output
    assert "一致率" in result.output


def test_doctor_never_prints_secret_values(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ESB_TOKEN", "doctor-secret-value-XYZ")
    monkeypatch.setenv("ITSM_TOKEN", "doctor-itsm-secret-ABC")
    result = CliRunner().invoke(main, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "doctor-secret-value-XYZ" not in result.output
    assert "doctor-itsm-secret-ABC" not in result.output
    assert "已设置" in result.output
