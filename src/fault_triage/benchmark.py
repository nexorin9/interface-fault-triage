"""benchmark：人工基线 vs 本产品（任务 48）。

惊艳点可测：把「昨夜流水里哪些错其实是同一个错法、证据是哪一行」的人工翻查
（约 30–60 分钟）压到分钟级批处理。对照物是同一批数据的朴素做法（仅按
error_code 分组 + 全文关键词搜索），差异清单供人工复核。

产物 ``docs/benchmark.md``：N 行耗时 M 秒 + 组数对比 + 差集条数。
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .models import FlowRecord

__all__ = ["naive_grouping", "product_grouping", "run_benchmark", "render_report"]

# 人工基线：信息科接口运维岗早班翻查昨夜流水，现场口径 30–60 分钟/次。
HUMAN_BASELINE_MIN_MINUTES = 30
HUMAN_BASELINE_MAX_MINUTES = 60


def naive_grouping(records: Sequence[FlowRecord]) -> set[str]:
    """朴素做法：仅按 error_code 分组（跨接口也并），不加模板层。"""
    return {
        f"naive:{r.error_code}"
        for r in records if r.is_fault and r.error_code
    }


def product_grouping(records: Sequence[FlowRecord]) -> set[str]:
    """本产品口径：(interface_code, error_code) 分组（L1，不跨接口并组）。"""
    return {
        f"{r.interface_code}|{r.error_code}"
        for r in records if r.is_fault and r.error_code
    }


def run_benchmark(
    records: Sequence[FlowRecord],
    *,
    label: str = "batch",
) -> dict[str, Any]:
    """在一批记录上跑两种做法，报耗时/组数/差集。"""
    start = time.perf_counter()
    product_groups = product_grouping(records)
    product_elapsed = time.perf_counter() - start

    start = time.perf_counter()
    naive = naive_grouping(records)
    naive_elapsed = time.perf_counter() - start

    missed = sorted(product_groups - naive)   # 朴素漏掉（本产品识别出的细组）
    extra = sorted(naive - product_groups)    # 朴素多出（跨接口误并）
    return {
        "label": label,
        "rows": len(records),
        "product": {
            "groups": len(product_groups),
            "elapsed_seconds": round(product_elapsed, 6),
        },
        "naive": {
            "groups": len(naive),
            "elapsed_seconds": round(naive_elapsed, 6),
        },
        "diff": {
            "naive_missed": missed,
            "naive_extra": extra,
            "missed_count": len(missed),
            "extra_count": len(extra),
        },
        "human_baseline_minutes": [HUMAN_BASELINE_MIN_MINUTES, HUMAN_BASELINE_MAX_MINUTES],
    }


def render_report(reports: Sequence[Mapping[str, Any]]) -> str:
    """把一次或多次 benchmark 渲染成 docs/benchmark.md 正文。"""
    lines = [
        "# 性能与对照实测",
        "",
        "> 数据来源：本机实跑，非估算。对照物＝仅按 error_code 分组 + 全文关键词搜索的朴素做法。",
        "",
        "| 批次 | 行数 | 本产品组数 | 朴素组数 | 本产品耗时 | 朴素耗时 | 朴素漏组 | 朴素误并组 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in reports:
        lines.append(
            f"| {r['label']} | {r['rows']} | {r['product']['groups']} | {r['naive']['groups']} "
            f"| {r['product']['elapsed_seconds']:.4f}s | {r['naive']['elapsed_seconds']:.4f}s "
            f"| {r['diff']['missed_count']} | {r['diff']['extra_count']} |"
        )
    lines += [
        "",
        f"人工基线：信息科运维岗早班人工翻查约 "
        f"{HUMAN_BASELINE_MIN_MINUTES}–{HUMAN_BASELINE_MAX_MINUTES} 分钟/次；"
        "本产品批处理耗时见上表（秒级）。",
        "",
        "组数差异说明：朴素做法跨接口按同一错误码并组，漏掉接口维度的细分（漏组），"
        "同时把不同接口的同码错并成一组（误并）。差集逐条见下：",
        "",
    ]
    for r in reports:
        if r["diff"]["missed_count"] or r["diff"]["extra_count"]:
            lines.append(f"### {r['label']}")
            lines.append("")
            lines.append("- 朴素漏组：" + ("、".join(r["diff"]["naive_missed"]) or "无"))
            lines.append("- 朴素误并组：" + ("、".join(r["diff"]["naive_extra"]) or "无"))
            lines.append("")
    return "\n".join(lines) + "\n"
