"""任务 12 边界：截断 JSON / 非法转义 / 超深嵌套不崩溃，计入异常计数。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator

estimate_json = get_estimator("json")

MALFORMED = [
    '{"a": 1, "b":',          # 截断
    '{"a": "\\q"}',           # 非法转义
    "[" * 1500 + "]" * 1500,  # 超深嵌套
]


def test_malformed_json_does_not_crash_and_counts_anomalies():
    result = estimate_json(MALFORMED)
    assert 0.0 <= result.score <= 1.0
    assert result.anomalies == 3
    assert result.detail["json_rows"] == 0


def test_mixed_valid_and_malformed_keeps_valid_shape():
    result = estimate_json(['{"a":1}', '{"a":2', '{"a":3}'])
    assert result.anomalies == 1
    assert result.detail["json_rows"] == 2
    assert result.score > 0.0
