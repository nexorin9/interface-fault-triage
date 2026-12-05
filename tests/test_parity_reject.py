"""任务 29：一致率不足则拒绝出包，失败报告 + 非 0 退出码 + 不留六件套。"""

from __future__ import annotations

import json

import pytest

from fault_triage.verify import (
    PACK_ARTIFACTS,
    ParityGateError,
    ParityResult,
    cluster_cases,
    enforce_parity_gate,
    load_gold_cases,
    parity_exit_code,
    run_parity,
)


def _flaky_result(tmp_path) -> ParityResult:
    cases = load_gold_cases()
    baseline = cluster_cases(cases)
    calls = []

    def flaky(_cases):
        calls.append(len(calls))
        return baseline if len(calls) == 1 else baseline[:5]

    return run_parity(
        cases,
        runner=flaky,
        batch_id="reject-batch",
        out_dir=tmp_path / "parity",
    )


def test_low_parity_rejects_pack_and_writes_failed_report(tmp_path) -> None:
    result = _flaky_result(tmp_path)
    assert result.rate < 0.90
    assert parity_exit_code(result) == 1

    batch_dir = tmp_path / "out" / "reject-batch"
    batch_dir.mkdir(parents=True)
    # 模拟上一次跑批留下的半成品六件套
    for name in PACK_ARTIFACTS[:2]:
        (batch_dir / name).write_text("half-product", encoding="utf-8")

    with pytest.raises(ParityGateError) as excinfo:
        enforce_parity_gate(result, out_dir=tmp_path / "out")
    assert "拒绝出包" in str(excinfo.value)
    assert excinfo.value.batch_dir == batch_dir

    failed = json.loads((batch_dir / "failed-parity.json").read_text(encoding="utf-8"))
    assert failed["verdict"] == "reject"
    assert failed["parity_rate"] == result.rate
    assert failed["threshold"] == 0.90
    assert failed["differences"]
    for diff in failed["differences"]:
        assert {"group_fp", "expected", "actual", "reason"} <= set(diff)
    assert len(failed["suggested_investigation_order"]) >= 3

    for name in PACK_ARTIFACTS:
        assert not (batch_dir / name).exists(), name


def test_gate_allows_pack_when_rate_reaches_threshold(tmp_path) -> None:
    result = ParityResult("ok-batch", ("fp1", "fp2"), ("fp1", "fp2"), 0.90, ())
    batch_dir = tmp_path / "out" / "ok-batch"
    batch_dir.mkdir(parents=True)
    (batch_dir / "failed-parity.json").write_text("{}", encoding="utf-8")

    enforce_parity_gate(result, out_dir=tmp_path / "out")

    assert parity_exit_code(result) == 0
    assert not (batch_dir / "failed-parity.json").exists()
