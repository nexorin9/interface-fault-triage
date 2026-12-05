"""任务 30 S4：Match / Diff / Skipped 三态齐备并正确渲染，Skipped 带非空原因。"""

from __future__ import annotations

import csv

from fault_triage.verify import (
    ClusterGroup,
    build_tristate,
    cluster_cases,
    load_gold_cases,
    write_tristate_report,
)


def test_three_states_are_rendered_with_reasons(tmp_path) -> None:
    groups = cluster_cases(load_gold_cases())
    expected = groups[:3]
    actual = [
        groups[0],
        groups[1],
        ClusterGroup(groups[2].group_fp, ("changed-member",), "R4:l2_concept_template"),
        ClusterGroup("extra-in-second", ("NEG-SIM-01",), "R9:singleton"),
    ]
    skipped = {groups[3].group_fp: "模型服务不可达，未做语义判定"}

    rows = build_tristate(expected, actual, skipped)
    statuses = {row.status for row in rows}
    assert statuses == {"Match", "Diff", "Skipped"}

    for row in rows:
        if row.status == "Skipped":
            assert row.reason.strip()
        if row.status == "Match":
            assert row.expected == row.actual == row.group_fp
    assert any(row.status == "Diff" and row.reason for row in rows)

    batch_dir = tmp_path / "out" / "tristate-batch"
    paths = write_tristate_report(rows, batch_dir, batch_id="tristate-batch")
    assert paths["md"].is_file() and paths["csv"].is_file()
    assert paths["md"].name == "parity-report.md"
    assert paths["csv"].name == "parity-report.csv"

    with paths["csv"].open(encoding="utf-8-sig", newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert len(csv_rows) == len(rows)
    assert {r["status"] for r in csv_rows} == statuses
    for row in csv_rows:
        assert {"status", "group_fp", "expected", "actual", "reason"} <= set(row)

    md = paths["md"].read_text(encoding="utf-8")
    assert "前后对拍三态报告" in md
    assert "Match" in md and "Diff" in md and "Skipped" in md
    assert "模型服务不可达，未做语义判定" in md


def test_skipped_without_reason_gets_default_reason() -> None:
    rows = build_tristate([], [], {"fp-no-reason": ""})
    assert len(rows) == 1
    assert rows[0].status == "Skipped"
    assert rows[0].reason.strip()
