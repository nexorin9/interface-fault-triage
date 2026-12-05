"""diff 域：按 hunk 内增删行相似度估算冗余。

源产物 ``offloads/mod.rs:92-98`` 的 ``DiffOffload`` 行重复度同源，差别在比较
单位是 diff hunk 而不是整行。裸 +/- 行、空 diff、无 hunk 头走明确降级分支。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Mapping, Sequence

from ..estimators import DomainResult, register_estimator
from .log_domain import line_template

__all__ = ["parse_diff", "hunk_template", "estimate_diff"]

_FIELD_RE = re.compile(r'^\s*[-+]\s*["\']?([A-Za-z_][\w.\-]*)["\']?\s*[:=]')


def parse_diff(text: str) -> dict[str, Any]:
    """解析 @@ hunk 与 +/- 行；非标准 diff 落 ``degraded=True``。"""
    lines = (text or "").splitlines()
    hunks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines:
        if line.startswith("@@"):
            current = {"header": line, "changes": []}
            hunks.append(current)
        elif line.startswith("---") or line.startswith("+++"):
            continue
        elif current is not None and (line.startswith("+") or line.startswith("-")):
            current["changes"].append(line)
        elif current is not None:
            current["changes"].append(" " + line.strip())
    if hunks:
        return {"hunks": hunks, "bare": [], "degraded": False}
    bare = [
        line
        for line in lines
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]
    return {"hunks": [], "bare": bare, "degraded": True}


def hunk_template(hunk: Mapping[str, Any]) -> str:
    """hunk 归一模板：同字段反复改动归一到同一模板。"""
    changes: list[str] = []
    for raw in hunk.get("changes", []):
        field = _FIELD_RE.match(str(raw))
        if field:
            changes.append(f"field:{field.group(1)}")
        else:
            changes.append(line_template(str(raw)))
    header = line_template(str(hunk.get("header", "")))
    return header + "|" + ";".join(changes)


def _text_of(item: Any) -> str:
    if isinstance(item, str):
        return item
    if hasattr(item, "raw_text"):
        return item.raw_text or item.error_message or ""
    if isinstance(item, Mapping):
        return str(item.get("text") or item.get("raw_text") or item.get("error_message") or "")
    return str(item)


@register_estimator("diff")
def estimate_diff(items: Sequence[Any]) -> DomainResult:
    """重复 hunk 越多冗余分越高；边界输入不崩溃，记 degraded 计数。"""
    rows = list(items)
    templates: list[str] = []
    degraded_count = 0
    for item in rows:
        parsed = parse_diff(_text_of(item))
        if parsed["degraded"]:
            degraded_count += 1
            bare = parsed["bare"]
            templates.append("bare|" + ";".join(line_template(line) for line in bare))
        else:
            for hunk in parsed["hunks"]:
                templates.append(hunk_template(hunk))

    total = len(templates)
    counts = Counter(templates)
    unique_ratio = len(counts) / total if total else 1.0
    dominant, dominant_count = counts.most_common(1)[0] if counts else ("", 0)
    return DomainResult(
        score=1.0 - unique_ratio,
        detail={
            "hunks": total,
            "unique_ratio": unique_ratio,
            "dominant_template": dominant,
            "dominant_ratio": dominant_count / total if total else 0.0,
            "degraded_rows": degraded_count,
        },
        anomalies=degraded_count,
    )
