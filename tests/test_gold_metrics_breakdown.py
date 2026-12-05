"""任务 27 S5：按六类负样本分别统计误判，指出拖低指标的类型。"""

from __future__ import annotations

from fault_triage.verify import (
    ClusterGroup,
    NEGATIVE_SUBTYPES,
    cluster_cases,
    evaluate_pairwise,
    load_gold_cases,
)


def test_breakdown_covers_all_six_negative_subtypes() -> None:
    metrics = evaluate_pairwise(load_gold_cases())
    for subtype in NEGATIVE_SUBTYPES:
        assert subtype in metrics.by_subtype, subtype
        assert metrics.by_subtype[subtype]["pairs"] > 0, subtype
    # 完美判定时不谎报「某类型拖低指标」
    assert metrics.fp == 0 and metrics.fn == 0
    assert metrics.worst_subtype is None


def test_breakdown_points_at_the_subtype_that_drags_metrics() -> None:
    """注入只误并「措辞相近根因不同」的内核，分层应把矛头指向这一类。"""
    cases = load_gold_cases()
    good = cluster_cases(cases)
    sim = [c["case_id"] for c in cases if c["subtype"] == "措辞相近根因不同"]

    def bad_cluster(_cases):
        merged = [g for g in good if not all(cid in sim for cid in g.case_ids)]
        merged.append(ClusterGroup("false-merge-sim", tuple(sorted(sim)), "R4:l2_concept_template"))
        return merged

    metrics = evaluate_pairwise(cases, clusterer=bad_cluster)
    assert metrics.fp > 0
    assert metrics.precision < 0.90
    stats = metrics.by_subtype["措辞相近根因不同"]
    assert stats["FP"] == metrics.fp, (stats["FP"], metrics.fp)
    assert metrics.worst_subtype == "措辞相近根因不同", metrics.worst_subtype

    # 其余五类没有被这一处误并拖累
    for subtype in NEGATIVE_SUBTYPES:
        if subtype != "措辞相近根因不同":
            assert metrics.by_subtype[subtype]["FP"] == 0
