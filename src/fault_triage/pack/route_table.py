"""路由决定表导出：把「哪一行走了哪个估算器」变成可交付 CSV。

厂商与主管复核时直接看分类依据，而不是黑盒。本模块只做导出函数；
运行摘要 stats 的最小版在别处实现。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from ..routing import RouteDecision

__all__ = ["ROUTE_TABLE_COLUMNS", "export_route_table", "route_stats"]

ROUTE_TABLE_COLUMNS = (
    "record_id",
    "source_line_no",
    "detected_type",
    "chosen_estimator",
    "reason",
    "raw_sha256",
)


def export_route_table(decisions: Iterable[RouteDecision], path: str | Path) -> Path:
    """导出 CSV；数据行数与输入记录数严格一致。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=ROUTE_TABLE_COLUMNS, extrasaction="ignore"
        )
        writer.writeheader()
        for decision in decisions:
            writer.writerow(decision.as_row())
    return target


def route_stats(
    decisions: Sequence[RouteDecision], scores: Mapping[str, float] | None = None
) -> dict[str, dict[str, float | int]]:
    """路由分布：各类型行数、占比与（可选）平均冗余分。"""
    total = len(decisions)
    counts: dict[str, int] = {}
    sums: dict[str, float] = {}
    for decision in decisions:
        kind = decision.detected_type
        counts[kind] = counts.get(kind, 0) + 1
        score = float((scores or {}).get(decision.record_id, 0.0))
        sums[kind] = sums.get(kind, 0.0) + score
    result: dict[str, dict[str, float | int]] = {}
    for kind, count in sorted(counts.items()):
        result[kind] = {
            "count": count,
            "ratio": round(count / total, 6) if total else 0.0,
            "avg_score": round(sums[kind] / count, 6) if count else 0.0,
        }
    return result
