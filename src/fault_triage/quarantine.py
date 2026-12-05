"""隔离带：解析失败行与截断行进 quarantine，零丢弃（规则 R6）。

批次结束时做计数恒等校验：

    total == kept + offloaded + quarantined

正常 / 部分失败 / 全失败三条路径都必须成立；不成立时该批标记失败
（抛 ``CountIdentityError``），绝不产出一份看起来正常但漏了行的包。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .gate import CountIdentityError, SegmentResult, count_identity_ok, verify_count_identity
from .models import QuarantinedRow

__all__ = [
    "QuarantineResult",
    "BatchCounts",
    "CountIdentityError",
    "quarantine_row",
    "quarantine_truncated",
    "quarantine_lines",
    "count_batch",
    "verify_count_identity",
    "count_identity_ok",
]


@dataclass(frozen=True)
class QuarantineResult:
    """一组隔离行及其计数。"""

    rows: tuple[QuarantinedRow, ...]
    kept: int = 0
    offloaded: int = 0
    total: int = 0

    @property
    def quarantined(self) -> int:
        return len(self.rows)

    @property
    def identity_ok(self) -> bool:
        return count_identity_ok(self.total, self.kept, self.offloaded, self.quarantined)

    def verify(self) -> bool:
        return verify_count_identity(self.total, self.kept, self.offloaded, self.quarantined)


@dataclass(frozen=True)
class BatchCounts:
    """批次计数与恒等判定。"""

    total: int
    kept: int
    offloaded: int
    quarantined: int
    degraded: int = 0

    @property
    def identity_ok(self) -> bool:
        return count_identity_ok(self.total, self.kept, self.offloaded, self.quarantined)

    def verify(self) -> bool:
        return verify_count_identity(self.total, self.kept, self.offloaded, self.quarantined)


def quarantine_row(source_line_no: int, raw_line: str, reason: str) -> QuarantinedRow:
    """构造一条隔离行，保留原始行号与失败原因。"""
    if source_line_no < 1:
        raise ValueError(f"source_line_no 必须 >= 1，收到 {source_line_no}")
    if not reason:
        raise ValueError("隔离行必须带非空 reason")
    return QuarantinedRow(
        source_line_no=source_line_no,
        reason=reason,
        raw_line=raw_line,
    )


def quarantine_truncated(source_line_no: int, raw_line: str) -> QuarantinedRow:
    """末行截断：单独的可分辨原因。"""
    return quarantine_row(source_line_no, raw_line, "truncated_row")


def quarantine_lines(
    lines: Iterable[str],
    parser: Callable[[str], Any],
    *,
    start_line_no: int = 1,
    reason_prefix: str = "parse_error",
) -> QuarantineResult:
    """逐行解析；失败行进隔离带而不是丢弃。

    ``parser`` 成功返回即算 kept；抛异常即隔离，原因带异常类型，便于人工
    分辨「缺字段」「非法 JSON」「编码异常」等不同失败。
    """
    rows: list[QuarantinedRow] = []
    kept = 0
    total = 0
    for offset, line in enumerate(lines):
        line_no = start_line_no + offset
        total += 1
        try:
            parser(line)
        except Exception as exc:
            rows.append(
                quarantine_row(line_no, line, f"{reason_prefix}:{type(exc).__name__}")
            )
        else:
            kept += 1
    result = QuarantineResult(rows=tuple(rows), kept=kept, offloaded=0, total=total)
    result.verify()
    return result


def count_batch(
    total_lines: int,
    gate_results: Iterable[SegmentResult],
    quarantined: Iterable[QuarantinedRow],
) -> BatchCounts:
    """汇总一批的门控结果与隔离行，校验计数恒等。

    - ``total_lines`` 是源文件物理行数（含被隔离的行）；
    - ``gate_results`` 覆盖所有成功解析的行（每行 retain 或 offload 二选一）；
    - ``quarantined`` 是隔离行。
    """
    kept = 0
    offloaded = 0
    degraded = 0
    for res in gate_results:
        kept += res.kept
        offloaded += res.offloaded
        degraded += res.degraded_count
    q_rows = tuple(quarantined)
    counts = BatchCounts(
        total=total_lines,
        kept=kept,
        offloaded=offloaded,
        quarantined=len(q_rows),
        degraded=degraded,
    )
    counts.verify()
    return counts
