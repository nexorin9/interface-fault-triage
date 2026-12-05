"""边界与校验（任务 50）。

两条硬边界：

1. **实体歧义**：同一 ``trace_id`` 出现在两个及以上 ``interface_code`` 时，
   属于实体绑定歧义（spec.md §5），这些行不进任何候选组，单独标「实体歧义」，
   并列出涉及接口；歧义行计入独立计数随包上报，**绝不静默丢弃**。
2. **空 / 边界输入**：空输入、只有成功行、只有一行非法行都要给出可读提示，
   不崩溃。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .merge.state import InvalidTransitionError, transition
from .models import FlowRecord, GroupState, RootCauseGroup

__all__ = [
    "AmbiguousTrace",
    "AmbiguityReport",
    "detect_trace_ambiguity",
    "partition_ambiguous",
    "describe_input",
    "EMPTY_INPUT_HINT",
]

EMPTY_INPUT_HINT = "本批无可用流水行，未生成取证包；请检查 --input 指向的文件与时间窗"
ONLY_SUCCESS_HINT = "本批只有成功行，无异常行，未生成根因组；取证包按空异常批次出"
ONLY_FAULT_HINT = "本批仅 1 条异常行，已单独成组，证据不足时请人工复核后再确认"


@dataclass(frozen=True)
class AmbiguousTrace:
    trace_id: str
    interfaces: tuple[str, ...]
    source_lines: tuple[int, ...]

    @property
    def reason(self) -> str:
        return f"实体歧义：trace_id={self.trace_id} 出现在多个接口 {', '.join(self.interfaces)}"


@dataclass
class AmbiguityReport:
    ambiguous: list[AmbiguousTrace] = field(default_factory=list)
    ambiguous_lines: set[int] = field(default_factory=set)

    @property
    def count(self) -> int:
        return len(self.ambiguous_lines)

    def as_dict(self) -> dict:
        return {
            "count": self.count,
            "items": [
                {
                    "trace_id": a.trace_id,
                    "interfaces": list(a.interfaces),
                    "source_lines": list(a.source_lines),
                    "reason": a.reason,
                }
                for a in self.ambiguous
            ],
        }


def detect_trace_ambiguity(records: Iterable[FlowRecord]) -> AmbiguityReport:
    """按 trace_id 聚合接口集合，接口数 ≥2 的判为实体歧义。"""
    by_trace: dict[str, dict[str, list[int]]] = {}
    for rec in records:
        tid = (rec.trace_id or "").strip()
        if not tid:
            continue  # 无 trace_id 的行由 R2 证据不足处理，不是本规则的对象
        by_trace.setdefault(tid, {}).setdefault(rec.interface_code, []).append(rec.source_line_no)

    report = AmbiguityReport()
    for tid in sorted(by_trace):
        interfaces = by_trace[tid]
        if len(interfaces) < 2:
            continue
        lines = tuple(sorted(ln for ls in interfaces.values() for ln in ls))
        report.ambiguous.append(
            AmbiguousTrace(
                trace_id=tid,
                interfaces=tuple(sorted(interfaces)),
                source_lines=lines,
            )
        )
        report.ambiguous_lines.update(lines)
    return report


def partition_ambiguous(
    records: Iterable[FlowRecord],
    report: AmbiguityReport | None = None,
) -> tuple[list[FlowRecord], list[FlowRecord], AmbiguityReport]:
    """返回 ``(可归组记录, 歧义记录, 报告)``；歧义记录不进任何候选组。"""
    rep = report if report is not None else detect_trace_ambiguity(records)
    clean: list[FlowRecord] = []
    ambiguous: list[FlowRecord] = []
    for rec in records:
        (ambiguous if rec.source_line_no in rep.ambiguous_lines else clean).append(rec)
    return clean, ambiguous, rep


def describe_input(records: list[FlowRecord]) -> str:
    """空 / 只有成功行 / 只有一行非法行三种边界的可读提示。"""
    if not records:
        return EMPTY_INPUT_HINT
    faults = [r for r in records if r.is_fault]
    if not faults:
        return ONLY_SUCCESS_HINT
    if len(faults) == 1:
        return ONLY_FAULT_HINT
    return ""
