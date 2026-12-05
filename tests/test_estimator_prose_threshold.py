"""任务 13：prose 阈值单调性——阈值越高，高冗余判定越少。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator

estimate_prose = get_estimator("prose")

ITEMS = [
    f"结算接口 order-{i:04d} 调用支付网关响应超时，耗时 {i + 100} 毫秒，请稍后再试"
    for i in range(60)
]


def test_higher_threshold_never_increases_redundancy_score():
    thresholds = [0.5, 0.7, 0.85, 0.95, 1.0]
    results = [estimate_prose(ITEMS, threshold=t) for t in thresholds]

    for result, threshold in zip(results, thresholds):
        assert result.detail["threshold"] == threshold
    for low, high in zip(results, results[1:]):
        assert low.score >= high.score
    assert results[0].score >= results[-1].score
