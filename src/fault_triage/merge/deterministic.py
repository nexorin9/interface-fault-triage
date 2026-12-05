"""确定性归并（第 1 层：error_code 相等聚类）。

规则 R3：同一 ``error_code`` → 同一候选根因组。

**注意**：接口错误码**没有国家统一标准**（各 ESB / 中间件自定），所以 R3 只能标
「经验推断」并进待确认清单；实现上必须保留「同一 error_code 也可能是不同根因」
的余地，因此本层只产出**候选组**（状态 ``merged_candidate``），不自动成组、
不开工单。同错误码**跨接口不并组**。

第 2 层（报文模板归一后相等，R4）由任务 21 展开；第 3 层（模型语义，R5）由
任务 22 展开。
"""

from __future__ import annotations

import hashlib
from typing import Iterable, Optional

from ..models import EvidenceRef, FlowRecord, GroupState, RootCauseGroup
from .normalize import normalize

__all__ = [
    "group_fp_for",
    "merge_l1",
    "group_fp_for_l2",
    "merge_l2",
    "merge_l2_uncovered",
]


def group_fp_for(interface_code: str, error_code: str) -> str:
    """组指纹：``sha256(interface_code|error_code)``。

    指纹只由内容决定 ⇒ 同批重跑得到同一组集合（前后对拍 R9 的前提）。
    """
    payload = f"{interface_code}|{error_code}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def merge_l1(
    records: Iterable[FlowRecord],
    window_start: str = "",
    window_end: str = "",
    offset: int = 0,
) -> list[RootCauseGroup]:
    """按 (接口编码, 错误码) 归并异常行，产出候选根因组。

    - 只处理异常行（错误 / 超时）；成功行不是根因组的对象；
    - 空错误码的行不进 L1（留给第 2 层模板归一）；
    - 同错误码跨接口不并组。
    """
    buckets: dict[tuple[str, str], list[FlowRecord]] = {}
    for rec in records:
        if not rec.is_fault:
            continue
        if not rec.error_code:
            continue
        buckets.setdefault((rec.interface_code, rec.error_code), []).append(rec)

    groups: list[RootCauseGroup] = []
    for idx, ((interface_code, error_code), rows) in enumerate(sorted(buckets.items()), start=1):
        rows = sorted(rows, key=lambda r: r.source_line_no)
        group = RootCauseGroup(
            group_id=f"G{idx + offset:03d}",
            interface_code=interface_code,
            error_code=error_code,
            group_fp=group_fp_for(interface_code, error_code),
            state=GroupState.MERGED_CANDIDATE,
            window_start=window_start,
            window_end=window_end,
            rationale=f"同一接口同一错误码 {error_code} 的 {len(rows)} 条异常行聚为一组（规则 R3，经验推断）",
        )
        for rec in rows:
            group.evidence_refs.append(
                EvidenceRef(
                    trace_id=rec.trace_id,
                    log_line=rec.source_line_no,
                    log_offset=rec.source_byte_offset,
                    cache_key=rec.cache_key,
                    raw_sha256=rec.raw_sha256,
                )
            )
        groups.append(group)
    return groups


def group_fp_for_l2(
    interface_code: str,
    template: str,
    error_codes: Iterable[str],
) -> str:
    """L2 组指纹：``sha256(interface_code|归一模板|错误码集合)``。

    错误码集合先去重再排序，因此：

    - 同内容两次运行得到同一指纹（前后对拍的前提）；
    - 模板相同但错误码集合不同的两组指纹必不相同（不碰撞）。
    """
    codes = sorted({code for code in error_codes if code})
    payload = f"{interface_code}|{template}|{','.join(codes)}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def merge_l2(
    records: Iterable[FlowRecord],
    window_start: str = "",
    window_end: str = "",
    offset: int = 0,
    *,
    only_uncovered: bool = False,
    l1_groups: Iterable[RootCauseGroup] = (),
) -> list[RootCauseGroup]:
    """L2：按归一模板聚类（规则 R4，经验推断，产出候选组）。

    - 默认对**全部异常行**按归一模板聚类：这正好覆盖「同一错法、不同错误码」
      的情形——这些行在 L1 里落在不同的 ``(接口, 错误码)`` 桶，L2 把它们并起来；
    - ``only_uncovered=True`` 时只处理 L1 未覆盖的异常行（空错误码行）；
    - 组内错误码集合多于一个时标 ``cross_code=True``——更可能是两条不同根因
      恰好措辞相似，必须留给人工确认；
    - 状态仍是 ``merged_candidate``，不自动成组、不开工单。
    """
    rows = [rec for rec in records if rec.is_fault]

    if only_uncovered:
        covered = {(g.interface_code, g.error_code) for g in l1_groups if g.error_code}
        rows = [
            rec for rec in rows if (rec.interface_code, rec.error_code) not in covered
        ]

    buckets: dict[tuple[str, str], list[FlowRecord]] = {}
    for rec in rows:
        template = normalize(rec.error_message or rec.raw_text).template
        buckets.setdefault((rec.interface_code, template), []).append(rec)

    groups: list[RootCauseGroup] = []
    for idx, ((interface_code, template), bucket_rows) in enumerate(sorted(buckets.items()), start=1):
        bucket_rows = sorted(bucket_rows, key=lambda r: r.source_line_no)
        codes = sorted({r.error_code for r in bucket_rows if r.error_code})
        cross_code = len(codes) > 1
        tag = "，跨错误码需人工确认" if cross_code else ""
        group = RootCauseGroup(
            group_id=f"G{idx + offset:03d}",
            interface_code=interface_code,
            error_code=codes[0] if codes else "",
            group_fp=group_fp_for_l2(interface_code, template, codes),
            state=GroupState.MERGED_CANDIDATE,
            window_start=window_start,
            window_end=window_end,
            rationale=(
                f"归一模板相同的 {len(bucket_rows)} 条异常行聚为一组"
                f"（规则 R4，经验推断{tag}）"
            ),
            cross_code=cross_code,
        )
        for rec in bucket_rows:
            group.evidence_refs.append(
                EvidenceRef(
                    trace_id=rec.trace_id,
                    log_line=rec.source_line_no,
                    log_offset=rec.source_byte_offset,
                    cache_key=rec.cache_key,
                    raw_sha256=rec.raw_sha256,
                )
            )
        groups.append(group)
    return groups


def merge_l2_uncovered(
    records: Iterable[FlowRecord],
    l1_groups: Iterable[RootCauseGroup],
    window_start: str = "",
    window_end: str = "",
    offset: int = 0,
) -> list[RootCauseGroup]:
    """只处理 L1 未覆盖记录的 L2 快捷入口。"""
    return merge_l2(
        records,
        window_start=window_start,
        window_end=window_end,
        offset=offset,
        only_uncovered=True,
        l1_groups=l1_groups,
    )
