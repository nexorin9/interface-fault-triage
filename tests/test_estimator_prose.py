"""任务 13：prose 域——同句式换参数重复 60 次冗余分高，60 条互异句子低。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD

estimate_prose = get_estimator("prose")


def test_same_sentence_pattern_60_times_scores_above_threshold():
    items = [
        f"结算接口 call-{i:04d} 调用上游服务超时，耗时 {3000 + i} 毫秒，请稍后重试"
        for i in range(60)
    ]
    result = estimate_prose(items)
    assert result.score > DEFAULT_BLOAT_THRESHOLD
    assert result.score > 0.9
    assert result.detail["clusters"] == 1
    assert result.detail["threshold"] == 0.85
    assert result.detail["largest_cluster"] == 60


def test_60_distinct_sentences_score_below_threshold():
    items = [
        "".join(chr(0x4E00 + 500 + i * 6 + j) for j in range(6))
        for i in range(60)
    ]
    result = estimate_prose(items)
    assert result.score < DEFAULT_BLOAT_THRESHOLD
    assert result.score == 0.0
    assert result.detail["clusters"] == 60
