"""任务 12：json 域——同形不同取值冗余分高，键集合各异冗余分低。"""

from __future__ import annotations

import json

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD

estimate_json = get_estimator("json")


def test_same_shape_different_values_score_above_threshold():
    items = [
        json.dumps({"code": i, "detail": {"msg": f"ok-{i}", "retry": i % 3}}, ensure_ascii=False)
        for i in range(100)
    ]
    result = estimate_json(items)
    assert result.score > DEFAULT_BLOAT_THRESHOLD
    assert result.score > 0.9
    assert result.detail["shape_count"] == 1
    assert result.detail["dominant_shape"]


def test_distinct_key_sets_score_below_threshold():
    items = [json.dumps({f"field_{i}": i}, ensure_ascii=False) for i in range(100)]
    result = estimate_json(items)
    assert result.score < DEFAULT_BLOAT_THRESHOLD
    assert result.score == 0.0
    assert result.detail["shape_count"] == 100
