"""log 域：同接口同状态码成功行的模板重复度 + 优先级稀释。

源产物 ``crates/headroom-core/src/transforms/pipeline/offloads/mod.rs:10-18``：
``LogOffload looks at line repetition + priority dilution``。本轮把域换成
「同接口同状态码成功行模板重复度」：重复越高越冗余、越可能可丢。
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from ..estimators import DomainResult, register_estimator

__all__ = ["line_template", "estimate_log"]

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_TS_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\b"
)
_HEX_RE = re.compile(r"\b0[xX][0-9a-fA-F]+\b")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_WS_RE = re.compile(r"\s+")


def line_template(text: str) -> str:
    """行模板归一：UUID / 时间戳 / 十六进制 / 数字 → 占位符，折空白。"""
    value = _UUID_RE.sub("<UUID>", text or "")
    value = _TS_RE.sub("<TS>", value)
    value = _HEX_RE.sub("<HEX>", value)
    value = _NUM_RE.sub("<NUM>", value)
    return _WS_RE.sub(" ", value).strip()


def _text_of(item: Any) -> str:
    if isinstance(item, str):
        return item
    if hasattr(item, "error_message"):
        return (item.error_message or getattr(item, "raw_text", "")) or ""
    if isinstance(item, Mapping):
        return str(item.get("error_message") or item.get("text") or item.get("raw_text") or "")
    return str(item)


def _bucket_of(item: Any, index: int) -> tuple[str, Any]:
    if hasattr(item, "interface_code"):
        return (str(item.interface_code), int(getattr(item, "status_code", -1)))
    if isinstance(item, Mapping):
        return (
            str(item.get("interface_code", "")),
            item.get("status_code", -1),
        )
    return ("", 0)


@register_estimator("log")
def estimate_log(items: Sequence[Any]) -> DomainResult:
    """返回 0–1 冗余分与可解释字段。

    ``bucket_size`` 桶大小 / ``unique_ratio`` 模板去重率 / ``dominant_template``
    主导模板；单条唯一行（桶大小 < 2）一律不算冗余。
    """
    rows = list(items)
    buckets: dict[tuple[str, Any], list[str]] = defaultdict(list)
    for idx, item in enumerate(rows):
        buckets[_bucket_of(item, idx)].append(line_template(_text_of(item)))

    total = len(rows)
    weighted_score = 0.0
    weighted_unique = 0.0
    all_templates = [t for templates in buckets.values() for t in templates]
    dominant_template, dominant_count = (
        Counter(all_templates).most_common(1)[0] if all_templates else ("", 0)
    )

    for templates in buckets.values():
        size = len(templates)
        if size < 2:
            bucket_score, unique_ratio = 0.0, 1.0
        else:
            counts = Counter(templates)
            unique_ratio = len(counts) / size
            bucket_score = 1.0 - unique_ratio
            dominant_ratio = counts.most_common(1)[0][1] / size
            # 优先级稀释：高频成功行占比高时上调（单条唯一行不参与）
            if size >= 3 and dominant_ratio >= 0.5:
                bucket_score = min(1.0, bucket_score + 0.1 * dominant_ratio)
        weighted_score += bucket_score * size
        weighted_unique += unique_ratio * size

    score = weighted_score / total if total else 0.0
    return DomainResult(
        score=score,
        detail={
            "bucket_size": total,
            "bucket_count": len(buckets),
            "unique_ratio": weighted_unique / total if total else 1.0,
            "dominant_template": dominant_template,
            "dominant_ratio": dominant_count / total if total else 0.0,
        },
    )
