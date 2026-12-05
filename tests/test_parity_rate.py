"""任务 28 S3：同批两次一致率 1.0；注入非确定性后一致率下降并被记录。"""

from __future__ import annotations

import json

from fault_triage.verify import ClusterGroup, cluster_cases, load_gold_cases, run_parity


def test_same_batch_twice_has_rate_one_and_parity_json(tmp_path) -> None:
    cases = load_gold_cases()
    out = tmp_path / "parity"
    result = run_parity(cases, batch_id="stable", out_dir=out)

    assert result.rate == 1.0
    assert result.differences == ()
    assert set(result.expected) == set(result.actual) == {g.group_fp for g in cluster_cases(cases)}

    payload = json.loads((out / "parity.json").read_text(encoding="utf-8"))
    assert payload["batch_id"] == "stable"
    assert payload["rate"] == 1.0
    assert payload["consistency_rate"] == 1.0
    assert "expected" in payload and "actual" in payload
    assert payload["differences"] == []


def test_injected_nondeterminism_reduces_rate_and_is_recorded(tmp_path) -> None:
    cases = load_gold_cases()
    baseline = cluster_cases(cases)
    calls = []

    def flaky(_cases):
        calls.append(len(calls))
        if len(calls) == 1:
            return baseline
        # 第二次少一组、多一组：模拟同一批输入得到不同结论。
        return baseline[1:] + [
            ClusterGroup("spurious-group", ("NEG-SIM-01",), "R9:singleton")
        ]

    out = tmp_path / "parity"
    result = run_parity(cases, runner=flaky, batch_id="flaky", out_dir=out)
    assert len(calls) == 2
    assert result.rate < 1.0
    assert result.differences

    payload = json.loads((out / "parity.json").read_text(encoding="utf-8"))
    assert payload["rate"] == result.rate
    assert payload["differences"]
    for diff in payload["differences"]:
        assert "group_fp" in diff and "expected" in diff and "actual" in diff and diff["reason"]
