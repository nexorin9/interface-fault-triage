"""任务 27 S4：pairwise 三条门槛 + 混淆矩阵落盘 + 失败打印误判明细。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from fault_triage.verify import (
    PRECISION_MIN,
    RECALL_MIN,
    REJECTION_MAX,
    REPORTS_DIR,
    ClusterGroup,
    GoldMetricError,
    check_gold_thresholds,
    evaluate_pairwise,
    format_misjudgments,
    load_gold_cases,
    write_gold_matrix,
)


def test_pairwise_metrics_meet_spec_thresholds() -> None:
    metrics = evaluate_pairwise(load_gold_cases())
    assert metrics.precision >= PRECISION_MIN, format_misjudgments(metrics)
    assert metrics.recall >= RECALL_MIN, format_misjudgments(metrics)
    assert metrics.rejection_rate <= REJECTION_MAX, format_misjudgments(metrics)
    # 混淆矩阵自洽：四个格子加起来正好是所有 case 对
    assert metrics.tp + metrics.fp + metrics.fn + metrics.tn == metrics.total_pairs
    assert metrics.positive_pairs == metrics.tp + metrics.fn
    check_gold_thresholds(metrics)


def test_gold_matrix_json_and_csv_land_in_reports() -> None:
    metrics = evaluate_pairwise(load_gold_cases())
    paths = write_gold_matrix(metrics)
    assert paths["json"] == REPORTS_DIR / "gold-matrix.json"
    assert paths["csv"] == REPORTS_DIR / "gold-matrix.csv"
    assert paths["json"].is_file() and paths["csv"].is_file()

    payload = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert payload["confusion_matrix"]["TP"] == metrics.tp
    assert payload["confusion_matrix"]["FP"] == metrics.fp
    assert payload["confusion_matrix"]["FN"] == metrics.fn
    assert payload["confusion_matrix"]["TN"] == metrics.tn
    assert payload["pairwise"]["precision"] >= PRECISION_MIN
    assert payload["pairwise"]["recall"] >= RECALL_MIN
    assert payload["pairwise"]["rejection_rate"] <= REJECTION_MAX
    assert set(payload["by_rule"]) >= {"R3:l1_error_code", "R4:l2_concept_template"}
    assert "by_subtype" in payload

    with paths["csv"].open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert any(r["dimension"] == "confusion" for r in rows)
    assert any(r["dimension"] == "rule" for r in rows)
    assert any(r["dimension"] == "subtype" for r in rows)


def test_failing_threshold_prints_misjudgment_details() -> None:
    """可证伪：注入一个把所有样例并成一组的内核，门槛必须失败并带明细。"""
    cases = load_gold_cases()
    ids = tuple(c["case_id"] for c in cases)

    def bad_cluster(_cases):
        return [ClusterGroup("all-in-one", ids, "R3:l1_error_code")]

    metrics = evaluate_pairwise(cases, clusterer=bad_cluster)
    assert metrics.precision < PRECISION_MIN
    with pytest.raises(GoldMetricError) as excinfo:
        check_gold_thresholds(metrics)
    message = str(excinfo.value)
    assert "误判明细" in message
    assert "precision" in message and "recall" in message and "拒判率" in message
    assert "FP" in message or "FN" in message
    assert cases[0]["case_id"] in message
    # 明细里按负样本类型分列
    assert "分层 措辞相近根因不同" in message
