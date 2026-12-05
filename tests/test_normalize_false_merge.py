"""任务 19 S5：金标准「同形误并」负样本不被归一成同一模板。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fault_triage.merge.normalize import normalize

GOLD = Path(__file__).resolve().parent / "gold" / "cases.jsonl"


def load_gold() -> list[dict]:
    return [json.loads(line) for line in GOLD.read_text(encoding="utf-8").splitlines() if line.strip()]


def split_contrast(text: str) -> tuple[str, str]:
    """负样本形如「本条：A；对照：B」，A/B 根因不同但措辞相近。"""
    head, sep, tail = text.partition("；对照：")
    assert sep, f"负样本缺少对照分隔：{text}"
    return head, tail


def test_similar_wording_different_root_cause_stays_different():
    cases = [
        c for c in load_gold()
        if c.get("subtype") == "措辞相近根因不同"
        and c.get("expected_verdict") == "different_root_cause"
    ]
    assert len(cases) == 15

    templates_a = []
    for case in cases:
        a, b = split_contrast(case["input"])
        norm_a = normalize(a)
        norm_b = normalize(b)
        assert norm_a.template != norm_b.template, case["case_id"]
        assert norm_a.restore() == a
        assert norm_b.restore() == b
        templates_a.append(norm_a.template)

    # 不同样例的同侧描述也不得一概归成同一模板
    assert len(set(templates_a)) == len(cases)


def test_canonical_false_merge_pair_is_not_normalized_to_same_template():
    """spec.md §8 的经典同形误并：connection refused vs connection reset。"""
    a = "本条：目标端口 connection refused，HIS 侧主动拒绝建链"
    b = "对照：connection reset by peer，对端中途重置已建立连接"
    assert normalize(a).template != normalize(b).template


def test_gold_positive_samples_normalize_without_losing_raw_text():
    positives = [c for c in load_gold() if c.get("expected_verdict") == "same_root_cause"]
    assert len(positives) >= 30
    for case in positives:
        result = normalize(case["input"])
        assert result.restore() == case["input"]
