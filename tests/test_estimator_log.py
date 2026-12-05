"""任务 11：log 域——100 行同模板冗余分高于阈值，100 行全唯一低于阈值。"""

from __future__ import annotations

import pytest

from fault_triage.estimators import get_estimator
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD

estimate_log = get_estimator("log")


def test_100_repeated_templates_score_above_threshold():
    rows = [
        {
            "interface_code": "ESB001",
            "status_code": 200,
            "error_message": f"call ok id={i} latency={i * 7}ms trace=abc{i}",
        }
        for i in range(100)
    ]
    result = estimate_log(rows)
    assert result.score > DEFAULT_BLOAT_THRESHOLD
    assert result.score > 0.9
    assert result.detail["bucket_size"] == 100
    assert 0 <= result.detail["unique_ratio"] < 0.1
    assert result.detail["dominant_template"]


def test_100_unique_rows_score_below_threshold():
    words = ["".join(chr(0x4E00 + i * 8 + j) for j in range(5)) for i in range(100)]
    rows = [
        {"interface_code": "ESB001", "status_code": 200, "error_message": word}
        for word in words
    ]
    result = estimate_log(rows)
    assert result.score < DEFAULT_BLOAT_THRESHOLD
    assert result.score == pytest.approx(0.0)
    assert result.detail["unique_ratio"] == pytest.approx(1.0)
