"""任务 29 S5：修掉不一致因素后重跑可正常出包，失败不留半成品。"""

from __future__ import annotations

import pytest

from fault_triage.verify import (
    PACK_ARTIFACTS,
    ParityGateError,
    cluster_cases,
    enforce_parity_gate,
    load_gold_cases,
    run_parity,
)


def _write_pack(batch_dir) -> None:
    """门禁通过后才写六件套（真实导出由 pack 模块替换）。"""
    for index, name in enumerate(PACK_ARTIFACTS):
        (batch_dir / name).write_text(f"pack-{index}", encoding="utf-8")


def test_failure_then_fix_then_clean_pack(tmp_path) -> None:
    cases = load_gold_cases()
    baseline = cluster_cases(cases)
    calls = []

    def flaky(_cases):
        calls.append(len(calls))
        return baseline if len(calls) == 1 else baseline[:5]

    out = tmp_path / "out"
    batch_dir = out / "resume-batch"
    batch_dir.mkdir(parents=True)

    # 第一次：不一致 → 拒绝出包，只留失败报告
    bad = run_parity(cases, runner=flaky, batch_id="resume-batch", out_dir=tmp_path / "parity")
    assert bad.rate < 0.90
    with pytest.raises(ParityGateError):
        enforce_parity_gate(bad, out_dir=out)
    assert (batch_dir / "failed-parity.json").exists()
    assert not any((batch_dir / name).exists() for name in PACK_ARTIFACTS)

    # 修掉非确定性因素（换成确定性 runner）后重跑
    good = run_parity(cases, batch_id="resume-batch", out_dir=tmp_path / "parity-fixed")
    assert good.rate == 1.0
    enforce_parity_gate(good, out_dir=out)
    assert not (batch_dir / "failed-parity.json").exists()
    assert not any((batch_dir / name).exists() for name in PACK_ARTIFACTS)

    _write_pack(batch_dir)
    assert all((batch_dir / name).is_file() for name in PACK_ARTIFACTS)
    assert not (batch_dir / "failed-parity.json").exists()

    # 重跑仍是同一批号、同一组集合（可接续、可 replay）
    again = run_parity(cases, batch_id="resume-batch", out_dir=tmp_path / "parity-again")
    assert again.rate == 1.0
    assert again.expected == good.expected == tuple(g.group_fp for g in baseline)
    assert (batch_dir / PACK_ARTIFACTS[0]).read_text(encoding="utf-8") == "pack-0"
