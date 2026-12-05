"""字段级：取值基数 vs 行数。

某字段 5000 行里只有 7 种取值，说明信息量低、重复度高。按字段权重合成冗余分，
输出 top 冗余字段列表；整列为空、单列缺失、列名带空格三种边界不崩溃。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..estimators import DomainResult, register_estimator

__all__ = ["estimate_field"]

#: 可从 FlowRecord 对象上读取的字段；传入 Mapping 时按原键读取。
_RECORD_FIELDS = ("interface_code", "direction", "status_code", "error_code", "status_kind")


def _as_mapping(item: Any) -> Mapping[str, Any]:
    if isinstance(item, Mapping):
        return item
    if hasattr(item, "__dict__"):
        return vars(item)
    return {"value": item}


def _clean_header(name: Any) -> str:
    """列名带空格/换行不影响统计，仅在输出时去空白。"""
    return str(name).strip().replace("\n", " ")


@register_estimator("field")
def estimate_field(rows: Sequence[Any]) -> DomainResult:
    """低基数字段冗余分高；高基数字段冗余分低。"""
    items = [_as_mapping(row) for row in rows]
    row_count = len(items)
    headers: list[str] = []
    seen: set[str] = set()
    for item in items:
        for key in item:
            cleaned = _clean_header(key)
            if cleaned not in seen:
                seen.add(cleaned)
                headers.append(cleaned)

    per_field: list[dict[str, Any]] = []
    weight_total = 0.0
    score_total = 0.0
    for header in headers:
        # 列名带空格：同时兼容原始键与清洗后的键
        present = 0
        values: list[str] = []
        for item in items:
            raw_value: Any = None
            found = False
            for key, value in item.items():
                if _clean_header(key) == header:
                    raw_value = value
                    found = True
                    break
            if found:
                present += 1
            text = "" if raw_value is None else str(raw_value).strip()
            if text:
                values.append(text)
        distinct = len(set(values))
        ratio = distinct / row_count if row_count else 0.0
        field_score = 1.0 - ratio
        weight = present / row_count if row_count else 0.0
        weight_total += weight
        score_total += field_score * weight
        per_field.append(
            {
                "field": header,
                "rows": row_count,
                "distinct": distinct,
                "distinct_ratio": round(ratio, 6),
                "redundancy": round(field_score, 6),
                "weight": round(weight, 6),
            }
        )

    score = score_total / weight_total if weight_total else 0.0
    per_field.sort(key=lambda d: (-d["redundancy"], d["field"]))
    return DomainResult(
        score=score,
        detail={
            "row_count": row_count,
            "field_count": len(headers),
            "top_fields": per_field[:10],
            "weighted_fields": round(weight_total, 6),
        },
    )
