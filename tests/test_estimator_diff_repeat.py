"""任务 14：同一字段在 diff 中反复改动被识别为同一模板。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD
from fault_triage.routing import route_text

estimate_diff = get_estimator("diff")

ITEMS = [
    f'@@ -10,2 +10,2 @@ context\n-"retry_delay": {i * 100}\n+"retry_delay": {i * 100 + 50}'
    for i in range(40)
]


def test_same_field_repeatedly_changed_is_one_template():
    result = estimate_diff(ITEMS)
    assert result.detail["unique_ratio"] < 0.1
    assert result.score > DEFAULT_BLOAT_THRESHOLD
    assert "field:retry_delay" in result.detail["dominant_template"]


def test_routed_diff_text_reaches_diff_estimator():
    for text in ITEMS[:3]:
        decision = route_text(text, source_line_no=1)
        assert decision.detected_type == "diff"
        assert decision.chosen_estimator == "diff"
