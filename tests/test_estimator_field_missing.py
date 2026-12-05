"""任务 15 边界：整列为空、单列缺失、列名带空格三种字段级输入不崩溃。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator

estimate_field = get_estimator("field")


def test_entirely_empty_column_does_not_crash():
    rows = [{"empty_col": "", "status": "200"} for _ in range(20)]
    result = estimate_field(rows)
    assert 0.0 <= result.score <= 1.0
    assert any(f["field"] == "empty_col" for f in result.detail["top_fields"])


def test_missing_column_in_some_rows_does_not_crash():
    rows = [{"a": "1"}, {"b": "2"}, {"a": "1"}, {"c": "3"}]
    result = estimate_field(rows)
    assert 0.0 <= result.score <= 1.0
    assert result.detail["field_count"] == 3
    assert {f["field"] for f in result.detail["top_fields"]} == {"a", "b", "c"}


def test_header_with_spaces_is_cleaned():
    rows = [{" status code ": "200", "error\nmessage": "timeout"} for _ in range(10)]
    result = estimate_field(rows)
    names = {f["field"] for f in result.detail["top_fields"]}
    assert "status code" in names
    assert "error message" in names
