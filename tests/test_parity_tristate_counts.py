"""任务 30 S5：三态计数之和 == 组总数；Skipped 必带 reason。"""

from __future__ import annotations

from fault_triage.verify import (
    ClusterGroup,
    build_tristate,
    cluster_cases,
    load_gold_cases,
    tristate_counts,
)


def test_counts_sum_to_total_group_universe() -> None:
    groups = cluster_cases(load_gold_cases())
    expected = groups[:-2]
    actual = groups[:-3] + [ClusterGroup("new-in-second", ("X",), "R9:singleton")]
    skipped = [{"group_fp": groups[-1].group_fp, "reason": "模型不可达"}]

    rows = build_tristate(expected, actual, skipped)
    counts = tristate_counts(rows)
    universe = (
        {g.group_fp for g in expected}
        | {g.group_fp for g in actual}
        | {groups[-1].group_fp}
    )
    assert counts["Match"] + counts["Diff"] + counts["Skipped"] == counts["total"]
    assert counts["total"] == len(rows) == len(universe)
    assert counts["Match"] > 0 and counts["Diff"] > 0 and counts["Skipped"] == 1
    assert sum(1 for r in rows if r.status == "Skipped") == counts["Skipped"]
    for row in rows:
        if row.status == "Skipped":
            assert row.reason.strip()


def test_duplicate_group_inputs_do_not_duplicate_rows() -> None:
    group = ClusterGroup("fp-once", ("a", "b"), "R3:l1_error_code")
    rows = build_tristate([group, group], [group, group])
    assert len(rows) == 1
    counts = tristate_counts(rows)
    assert counts["total"] == 1 and counts["Match"] == 1


def test_empty_report_has_zero_counts() -> None:
    rows = build_tristate([], [], [])
    counts = tristate_counts(rows)
    assert counts == {"Match": 0, "Diff": 0, "Skipped": 0, "total": 0}
