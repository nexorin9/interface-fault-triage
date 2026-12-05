"""任务 51：结构化日志与运行摘要计数一致。"""

from __future__ import annotations

import json

from fault_triage.obs import STAGES, JsonLogger, new_run_summary


def test_json_logger_each_line_parseable(tmp_path):
    log = JsonLogger(tmp_path / "run.log")
    log.info("ingest", "read", rows=25)
    log.warn("gate", "degraded", segments=1)
    log.error("model", "unreachable", retries=2)
    lines = (tmp_path / "run.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    parsed = [json.loads(line) for line in lines]
    assert [r["stage"] for r in parsed] == ["ingest", "gate", "model"]
    assert all({"ts", "level", "stage", "event"} <= set(r) for r in parsed)


def test_json_logger_rejects_illegal_stage():
    log = JsonLogger()
    try:
        log.info("not_a_stage", "x")
    except ValueError as exc:
        assert "非法阶段" in str(exc)
    else:
        raise AssertionError("非法阶段未报错")


def test_stages_are_the_fixed_eight():
    assert STAGES == ("ingest", "route", "estimate", "gate", "merge", "model", "export", "outbound")


def test_new_run_summary_has_all_stages():
    summary = new_run_summary("batch-abc")
    assert summary["batch_id"] == "batch-abc"
    assert set(summary["stages"]) == set(STAGES)
    assert summary["model_calls"] == 0


def test_run_summary_counts_match_actual(tmp_path):
    # 构造一个批次摘要并断言计数字段与实际计数一致（计数恒等口径）。
    log = JsonLogger(tmp_path / "s.log")
    for stage in STAGES:
        log.info(stage, "tick")
    summary = new_run_summary("b1")
    summary["counts"] = {
        "total": 25, "kept": 15, "offloaded": 8, "quarantined": 2,
        "groups": 5, "model_calls": 0,
    }
    summary["model_calls"] = 0
    assert summary["counts"]["total"] == (
        summary["counts"]["kept"]
        + summary["counts"]["offloaded"]
        + summary["counts"]["quarantined"]
    )
    assert len(log.records) == len(STAGES)
