"""任务 14 边界：裸 +/- 行、空 diff、只有 @@ 头的空 hunk 不崩溃且明确降级。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator
from fault_triage.estimators.diff_domain import parse_diff

estimate_diff = get_estimator("diff")


def test_bare_plus_minus_lines_degrade_without_crash():
    result = estimate_diff(["+added line\n-removed line"])
    assert 0.0 <= result.score <= 1.0
    assert result.detail["degraded_rows"] == 1
    assert parse_diff("+a\n-b")["degraded"] is True


def test_empty_diff_degrades_without_crash():
    result = estimate_diff([""])
    assert result.score == 0.0
    assert parse_diff("")["degraded"] is True


def test_hunk_header_only_does_not_crash():
    text = "@@ -1,3 +1,3 @@"
    parsed = parse_diff(text)
    assert parsed["degraded"] is False
    result = estimate_diff([text, text])
    assert 0.0 <= result.score <= 1.0
    assert result.detail["hunks"] == 2
