"""任务 5 S4：金标准夹具结构、规模与自洽性校验。

判定内核必须先在金标准上被证伪，因此本测试先于内核实现落地。
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

GOLD_DIR = Path(__file__).resolve().parent / "gold"
CASES = GOLD_DIR / "cases.jsonl"

REQUIRED_FIELDS = (
    "case_id",
    "input",
    "expected_verdict",
    "expected_basis",
    "expected_group_id",
    "is_negative",
    "source",
    "annotator",
    "subtype",
)

VERDICTS = {"same_root_cause", "different_root_cause", "undecidable"}

# 六类负样本的门槛（spec.md §7）
NEGATIVE_QUOTA = {
    "措辞相近根因不同": 15,
    "同根因措辞完全不同": 20,
    "应拒判": 8,
    "字段缺失/编码异常": 8,
    "时间戳乱序": 5,
    "重复投递": 4,
}

# subtype → (is_negative, verdict)
CONSISTENCY = {
    "positive": (False, "same_root_cause"),
    "措辞相近根因不同": (True, "different_root_cause"),
    "同根因措辞完全不同": (True, "same_root_cause"),
    "应拒判": (True, "undecidable"),
    "字段缺失/编码异常": (True, "undecidable"),
    "时间戳乱序": (True, "same_root_cause"),
    "重复投递": (True, "same_root_cause"),
}


def _load_cases() -> list[dict]:
    assert CASES.is_file(), f"缺少金标准夹具：{CASES}"
    rows = []
    for line_no, line in enumerate(CASES.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        assert isinstance(row, dict), f"cases.jsonl 第 {line_no} 行不是对象"
        rows.append(row)
    return rows


def test_case_count_and_negative_ratio() -> None:
    rows = _load_cases()
    assert len(rows) >= 60, f"金标准至少 60 例，实际 {len(rows)}"
    negative = [r for r in rows if r["is_negative"] is True]
    assert len(negative) >= 33, f"负样本至少 33 例，实际 {len(negative)}"
    assert len(negative) / len(rows) >= 0.55, (
        f"负样本占比需 ≥55%，实际 {len(negative)}/{len(rows)}"
    )


def test_negative_subtype_quota() -> None:
    rows = _load_cases()
    counts = Counter(r["subtype"] for r in rows if r["is_negative"] is True)
    for subtype, minimum in NEGATIVE_QUOTA.items():
        assert counts[subtype] >= minimum, (
            f"负样本子类型 {subtype} 需 ≥{minimum} 例，实际 {counts[subtype]}"
        )
    assert set(counts) == set(NEGATIVE_QUOTA), (
        f"负样本子类型超出六类枚举：{set(counts) - set(NEGATIVE_QUOTA)}"
    )


def test_required_fields_non_empty() -> None:
    rows = _load_cases()
    for r in rows:
        for field in REQUIRED_FIELDS:
            assert field in r, f"{r.get('case_id')} 缺字段 {field}"
            value = r[field]
            assert value is not None and str(value).strip() != "", (
                f"{r['case_id']} 的 {field} 为空"
            )
        assert r["expected_verdict"] in VERDICTS, (
            f"{r['case_id']} verdict 非法：{r['expected_verdict']}"
        )


def test_is_negative_consistent_with_verdict_and_subtype() -> None:
    rows = _load_cases()
    for r in rows:
        expected_negative, expected_verdict = CONSISTENCY[r["subtype"]]
        assert r["is_negative"] is expected_negative, (
            f"{r['case_id']} is_negative 与 subtype 不一致"
        )
        assert r["expected_verdict"] == expected_verdict, (
            f"{r['case_id']} verdict 与 subtype 不一致"
        )

        group_id = r["expected_group_id"]
        if expected_verdict == "undecidable":
            assert group_id == "UNASSIGNED", f"{r['case_id']} 拒判必须 UNASSIGNED"
        elif expected_verdict == "different_root_cause":
            assert group_id.startswith("SOLO-"), f"{r['case_id']} 不同根因须独占组号"
        else:
            assert not group_id.startswith("SOLO-"), (
                f"{r['case_id']} 同根因不得使用独占组号"
            )


def test_group_id_sharing_semantics() -> None:
    rows = _load_cases()
    shared = Counter(r["expected_group_id"] for r in rows)
    solo_ids = {r["case_id"] for r in rows if r["expected_verdict"] == "different_root_cause"}
    for r in rows:
        if r["expected_verdict"] == "same_root_cause":
            assert shared[r["expected_group_id"]] >= 2, (
                f"{r['case_id']} 的同根因组 {r['expected_group_id']} 没有第二条样例"
            )
        elif r["expected_verdict"] == "different_root_cause":
            assert shared[r["expected_group_id"]] == 1, (
                f"{r['case_id']} 的不同根因组号被复用"
            )
    assert len(solo_ids) == NEGATIVE_QUOTA["措辞相近根因不同"]


def test_case_ids_unique() -> None:
    rows = _load_cases()
    ids = [r["case_id"] for r in rows]
    assert len(ids) == len(set(ids)), "金标准 case_id 必须唯一"
