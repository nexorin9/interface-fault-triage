"""任务 28 S4：分片并行与串行结果一致，并行不得改变结论。"""

from __future__ import annotations

from fault_triage.verify import cluster_cases, cluster_sharded, load_gold_cases


def _signature(groups) -> list[tuple[str, tuple[str, ...]]]:
    return [(g.group_fp, g.case_ids) for g in groups]


def test_parallel_shards_match_serial_shards() -> None:
    cases = load_gold_cases()
    serial = cluster_sharded(cases, shards=4, parallel=False)
    parallel = cluster_sharded(cases, shards=4, parallel=True)
    assert _signature(serial) == _signature(parallel)


def test_sharding_does_not_change_single_run_conclusion() -> None:
    cases = load_gold_cases()
    baseline = _signature(cluster_cases(cases))
    for shards in (1, 2, 7):
        assert _signature(cluster_sharded(cases, shards=shards, parallel=False)) == baseline
        assert _signature(cluster_sharded(cases, shards=shards, parallel=True)) == baseline


def test_run_parity_of_sharded_runs_is_perfect() -> None:
    """两次分片并行跑出来的组集合也应完全一致。"""
    from fault_triage.verify import compare_runs

    cases = load_gold_cases()
    first = cluster_sharded(cases, shards=3, parallel=True)
    second = cluster_sharded(cases, shards=5, parallel=True)
    result = compare_runs(first, second, batch_id="sharded")
    assert result.rate == 1.0
    assert result.differences == ()
