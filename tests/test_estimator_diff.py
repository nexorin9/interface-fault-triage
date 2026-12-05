"""任务 14：diff 域——同一 hunk 反复改动 50 次冗余分高，50 个互异 hunk 低。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD

estimate_diff = get_estimator("diff")


def test_50_repeated_hunks_score_above_threshold():
    items = [
        f'@@ -1,3 +1,3 @@\n-"timeout": {1000 + i}\n+"timeout": {3000 + i}'
        for i in range(50)
    ]
    result = estimate_diff(items)
    assert result.score > DEFAULT_BLOAT_THRESHOLD
    assert result.score > 0.9
    assert result.detail["hunks"] == 50
    assert "field:timeout" in result.detail["dominant_template"]


def test_50_distinct_hunks_score_below_threshold():
    items = [
        f'@@ -{i},1 +{i},1 @@\n-"custom_field_{i}": 1\n+"custom_field_{i}": 2'
        for i in range(50)
    ]
    result = estimate_diff(items)
    assert result.score < DEFAULT_BLOAT_THRESHOLD
    assert result.score == 0.0
    assert result.detail["unique_ratio"] == 1.0
