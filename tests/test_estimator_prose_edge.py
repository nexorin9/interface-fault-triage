"""任务 13 边界：短句、中英混排、含换行的多行错误描述不崩溃且不误判高冗余。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD

estimate_prose = get_estimator("prose")


def test_short_sentences_are_not_high_redundancy():
    result = estimate_prose(["错误", "超时", "失败", "拒绝"])
    assert 0.0 <= result.score < DEFAULT_BLOAT_THRESHOLD
    assert result.detail["rows"] == 4


def test_mixed_cn_en_and_multiline_descriptions_do_not_crash():
    items = [
        "user 结算 timeout after 30000ms\nsecond line: retry later",
        "user 结算 timeout after 40000ms",
        "第三方返回 HTTP 502\nbad gateway 请重试",
    ]
    result = estimate_prose(items)
    assert 0.0 <= result.score <= 1.0
    assert result.detail["rows"] == 3
    assert result.detail["clusters"] >= 1
