"""json 域：结构重复度 + 无损重排等价校验。

源产物 ``crates/headroom-core/src/transforms/pipeline/mod.rs:33-38`` 的
``ReformatTransform`` 语义：压空格前后 ``json.loads`` 结果逐字段相等。
本轮 ``reformat_json`` 只去字符串外的空白与换行，保留键序与数值表示。
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Mapping, Sequence

from ..estimators import DomainResult, register_estimator

__all__ = ["reformat_json", "shape_fingerprint", "estimate_json"]

_MAX_DEPTH = 64


class _TooDeep(ValueError):
    """嵌套超过结构指纹的深度上限，按畸形样本计入异常。"""


def reformat_json(text: str) -> str:
    """无损重排：仅去掉字符串外的空白/换行，键序与数值表示原样保留。"""
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in text or "":
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
        elif ch in " \t\r\n":
            continue
        else:
            out.append(ch)
    return "".join(out)


def _shape(obj: Any, depth: int = 0) -> str:
    """嵌套形状指纹：键集合 + 类型形状，忽略具体取值。"""
    if depth > _MAX_DEPTH:
        raise _TooDeep("嵌套深度超过上限")
    if isinstance(obj, dict):
        return "{" + ",".join(f"{k}:{_shape(obj[k], depth + 1)}" for k in sorted(obj)) + "}"
    if isinstance(obj, list):
        inner = _shape(obj[0], depth + 1) if obj else ""
        return f"[{inner}#{len(obj)}]"
    if isinstance(obj, bool):
        return "b"
    if obj is None:
        return "null"
    if isinstance(obj, (int, float)):
        return "n"
    return "s"


def shape_fingerprint(value: Any) -> str:
    try:
        return _shape(value)
    except _TooDeep:
        return "!DEEP"


def _text_of(item: Any) -> str:
    if isinstance(item, str):
        return item
    if hasattr(item, "raw_text"):
        return item.raw_text or item.error_message or ""
    if isinstance(item, Mapping):
        return str(item.get("text") or item.get("raw_text") or item.get("error_message") or "")
    return str(item)


@register_estimator("json")
def estimate_json(items: Sequence[Any]) -> DomainResult:
    """同形率越高冗余分越高；畸形输入计入 anomalies 而非抛栈。"""
    rows = list(items)
    shapes: list[str] = []
    anomalies = 0
    for item in rows:
        text = _text_of(item).strip()
        try:
            parsed = json.loads(text)
            if not isinstance(parsed, (dict, list)):
                raise ValueError("JSON 顶层不是对象或数组")
            shapes.append(_shape(parsed))
        except (ValueError, TypeError, RecursionError, _TooDeep):
            anomalies += 1
            # 畸形样本按唯一形状计，不抬高冗余分
            shapes.append(f"!ERR{len(shapes)}")

    total = len(rows)
    counts = Counter(shapes)
    unique_ratio = len(counts) / total if total else 1.0
    dominant_shape, dominant_count = counts.most_common(1)[0] if counts else ("", 0)
    return DomainResult(
        score=1.0 - unique_ratio,
        detail={
            "shape_count": len(counts),
            "unique_ratio": unique_ratio,
            "dominant_shape": dominant_shape,
            "dominant_ratio": dominant_count / total if total else 0.0,
            "json_rows": total - anomalies,
        },
        anomalies=anomalies,
    )
