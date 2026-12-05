"""任务 15：字段级——5000 行 7 取值低基数冗余分高，每行唯一冗余分低。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD

estimate_field = get_estimator("field")


def test_low_cardinality_field_scores_high():
    rows = [
        {"status": f"status-{i % 7}", "code": f"E{i % 3}"}
        for i in range(5000)
    ]
    result = estimate_field(rows)
    assert result.score > DEFAULT_BLOAT_THRESHOLD
    assert result.score > 0.9
    assert result.detail["row_count"] == 5000
    by_name = {f["field"]: f for f in result.detail["top_fields"]}
    assert by_name["status"]["distinct"] == 7
    assert by_name["status"]["redundancy"] > 0.99
    assert by_name["code"]["distinct"] == 3


def test_high_cardinality_field_scores_low():
    rows = [{"trace_id": f"trace-{i:06d}"} for i in range(5000)]
    result = estimate_field(rows)
    assert result.score < DEFAULT_BLOAT_THRESHOLD
    assert result.score == 0.0
    assert result.detail["top_fields"][0]["distinct_ratio"] == 1.0
