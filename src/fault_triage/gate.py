"""两级门控。

源产品的门控是**单级阈值判断**（``crates/headroom-core/src/transforms/pipeline/orchestrator.rs:143-152``：
``run_it = score >= bloat_threshold OR (reformat_ratio > offload_fallback_ratio AND score > 0)``，
未过门控则**跳过而非报错**）。

本轮在估算器**之前**加一级「错误行硬保底」（规则 R1）：任何错误 / 超时 /
带错误码的行永不进入可丢通道——错误行保留率必须 100%。

第二级门控：冗余分 ≥ 阈值才允许进入可丢通道；重排比已足够时整段跳过
（保留原文但不寻址）。跳过是正常判定，不是错误。

任何一段处理失败都不得静默改数据：整段降级为「保留」并记 degraded 计数，
不抛栈中断整批（规则 R6）。

依据：国卫医发〔2018〕8号《医疗质量安全核心制度要点》十八（二）4 真实性 / 完整性 /
**溯源性**、（二）7 **追溯机制**（见 round 根 ``spec.md`` §3 R1）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace

from .models import FlowRecord, QuarantinedRow, StatusKind

__all__ = [
    "GateDecision",
    "DEFAULT_BLOAT_THRESHOLD",
    "DEFAULT_OFFLOAD_FALLBACK_RATIO",
    "SKIP_REASONS",
    "SkipRecord",
    "SegmentResult",
    "CountIdentityError",
    "retain_hard",
    "estimate_redundancy",
    "score_success_rows",
    "decide",
    "make_skip",
    "gate_segment",
    "annotate_gate_reason",
    "verify_count_identity",
    "count_identity_ok",
    "summarize_counts",
]

#: 冗余阈值：冗余分 ≥ 阈值才允许进入可丢通道。
DEFAULT_BLOAT_THRESHOLD = 0.5

#: 重排比兜底阈值：重排后体积已经足够小 ⇒ 整段跳过，不再做原文寻址。
DEFAULT_OFFLOAD_FALLBACK_RATIO = 0.8

#: skip 的 reason 枚举。skipped 是正常判定，不是错误。
SKIP_REASONS = frozenset(
    {
        "low_redundancy",              # 冗余分 < 阈值
        "reformat_ratio_sufficient",   # 重排比已足够，不必 offload
        "processing_degraded",         # 处理异常，整段降级为保留
    }
)

_DIGIT_RE = re.compile(r"\d")


class CountIdentityError(AssertionError):
    """计数恒等被破坏：``total != kept + offloaded + quarantined``。"""

    def __init__(self, total: int, kept: int, offloaded: int, quarantined: int):
        self.total = total
        self.kept = kept
        self.offloaded = offloaded
        self.quarantined = quarantined
        super().__init__(
            f"计数恒等不成立：total={total} != kept={kept} + offloaded={offloaded} "
            f"+ quarantined={quarantined}"
        )


@dataclass(frozen=True)
class GateDecision:
    """门控判定结果。

    - ``retain``：行留在证据表里（原文内联）；
    - ``offload``：行只留取回键，原文进本机原文库（可按键取回逐字原文）；
    - 两者互斥，三条去向合计 = 总行数（``total == kept + offloaded + quarantined``）。

    新增字段都带默认值，原有 ``GateDecision(retain, offload, reason, score,
    threshold)`` 构造方式继续可用。
    """

    retain: bool
    offload: bool
    reason: str
    score: float
    threshold: float
    gate_reason: str = ""    # 命中判据（写入每条记录的 gate_reason）
    skipped: bool = False    # 是否属于「跳过」（正常判定）
    degraded: bool = False   # 是否由处理异常降级而来

    @property
    def skip_reason(self) -> str:
        """从完整 reason 中取出 skip 枚举值；非 skip 返回空串。"""
        if not self.skipped:
            return ""
        for candidate in SKIP_REASONS:
            if candidate in self.reason:
                return candidate
        return ""


@dataclass(frozen=True)
class SkipRecord:
    """一段的跳过记录：``(segment_id, reason, score, threshold)``。"""

    segment_id: str
    reason: str
    score: float
    threshold: float

    def __post_init__(self) -> None:
        if self.reason not in SKIP_REASONS:
            raise ValueError(
                f"非法 skip reason {self.reason!r}；允许取值：{sorted(SKIP_REASONS)}"
            )


@dataclass
class SegmentResult:
    """一段门控的结果与计数。"""

    segment_id: str
    decisions: dict[int, GateDecision] = field(default_factory=dict)  # by source_line_no
    skips: list[SkipRecord] = field(default_factory=list)
    quarantined: list[QuarantinedRow] = field(default_factory=list)
    degraded_count: int = 0

    @property
    def kept(self) -> int:
        return sum(1 for d in self.decisions.values() if d.retain)

    @property
    def offloaded(self) -> int:
        return sum(1 for d in self.decisions.values() if d.offload)

    @property
    def quarantined_count(self) -> int:
        return len(self.quarantined)

    @property
    def total(self) -> int:
        return len(self.decisions) + len(self.quarantined)

    @property
    def identity_ok(self) -> bool:
        return count_identity_ok(
            self.total, self.kept, self.offloaded, self.quarantined_count
        )


def retain_hard(record: FlowRecord) -> tuple[bool, str]:
    """第一级：错误 / 超时 / 带错误码的行硬保底。

    纯确定性判定，**不接受模型参与**（规则 R1）。
    返回 ``(是否硬保底, 命中的判据)``。
    """
    if record.status_kind is StatusKind.TIMEOUT:
        return True, "R1:hard_keep:status_kind=timeout"
    if record.status_kind is StatusKind.ERROR:
        return True, "R1:hard_keep:status_kind=error"
    if record.error_code:
        return True, "R1:hard_keep:error_code_present"
    if record.status_code >= 400:
        return True, "R1:hard_keep:status_code>=400"
    return False, ""


def _row_template(record: FlowRecord) -> str:
    """行模板：把数字折叠掉后的骨架。

    最小版模板归一（数字 → ``#``）用于本任务的冗余估算；完整的四类占位符
    归一器（数字 / ISO 时间戳 / UUID / 十六进制）由任务 19 落在
    ``merge/normalize.py``，届时门控改为委托该模块。
    """
    base = record.error_message or record.raw_text
    return _DIGIT_RE.sub("#", base)


def estimate_redundancy(record: FlowRecord, bucket_templates: dict[tuple[str, int], list[str]]) -> float:
    """单行冗余分：同桶内「重复模板」占比。

    桶 = (接口编码, 数字状态码)。桶内全是唯一行 ⇒ 冗余分 0（不冗余，不该丢）；
    桶内全是同一模板 ⇒ 冗余分接近 1。
    """
    key = (record.interface_code, record.status_code)
    templates = bucket_templates.get(key)
    if not templates:
        return 0.0
    own = _row_template(record)
    same = sum(1 for t in templates if t == own)
    return same / len(templates)


def score_success_rows(records: Iterable[FlowRecord]) -> dict[int, float]:
    """给每个成功行算冗余分（按 source_line_no 索引返回）。"""
    buckets: dict[tuple[str, int], list[str]] = {}
    for rec in records:
        if rec.is_fault:
            continue
        buckets.setdefault((rec.interface_code, rec.status_code), []).append(_row_template(rec))
    scores: dict[int, float] = {}
    for rec in records:
        if rec.is_fault:
            continue
        scores[rec.source_line_no] = estimate_redundancy(rec, buckets)
    return scores


def _skip_decision(
    record: FlowRecord,
    score: float,
    threshold: float,
    reason_key: str,
) -> GateDecision:
    reason = f"skip:{reason_key}"
    return GateDecision(
        retain=True,
        offload=False,
        reason=reason,
        score=score,
        threshold=threshold,
        gate_reason=f"{reason}:source_line_no={record.source_line_no}",
        skipped=True,
    )


def decide(
    record: FlowRecord,
    score: float,
    threshold: float = DEFAULT_BLOAT_THRESHOLD,
    *,
    reformat_ratio: float = 0.0,
    fallback_ratio: float = DEFAULT_OFFLOAD_FALLBACK_RATIO,
) -> GateDecision:
    """综合两级门控，给出该行的去向。

    判定顺序（纯确定性，不调用任何模型）：

    1. 第一级硬保底：错误 / 超时 / 带错误码 ⇒ retain；
    2. 重排比已足够（``reformat_ratio > fallback_ratio``）⇒ 整段 skip；
    3. 冗余分 < 阈值 ⇒ skip（保留原文，不寻址）；
    4. 冗余分 ≥ 阈值 ⇒ offload。

    旧调用 ``decide(record, score)`` 语义保持不变：高冗余 offload、低冗余 retain。
    """
    hard, hit = retain_hard(record)
    if hard:
        return GateDecision(
            retain=True,
            offload=False,
            reason=hit,
            score=score,
            threshold=threshold,
            gate_reason=hit,
        )
    # 第二级：重排比判据优先于冗余分判据。
    if reformat_ratio > fallback_ratio:
        return _skip_decision(record, score, threshold, "reformat_ratio_sufficient")
    if score < threshold:
        return _skip_decision(record, score, threshold, "low_redundancy")
    return GateDecision(
        retain=False,
        offload=True,
        reason="offload:redundancy>=threshold",
        score=score,
        threshold=threshold,
        gate_reason=f"redundancy={score:.4f}>=threshold={threshold:.4f}",
    )


def make_skip(segment_id: str, reason: str, score: float, threshold: float) -> SkipRecord:
    """构造一条 skip 记录，并校验 reason 取值合法。"""
    return SkipRecord(segment_id=segment_id, reason=reason, score=score, threshold=threshold)


def gate_segment(
    records: Iterable[FlowRecord],
    scores: Mapping[int, float] | None = None,
    *,
    threshold: float = DEFAULT_BLOAT_THRESHOLD,
    reformat_ratio: float = 0.0,
    fallback_ratio: float = DEFAULT_OFFLOAD_FALLBACK_RATIO,
    segment_id: str = "",
    scorer: Callable[[list[FlowRecord]], Mapping[int, float]] | None = None,
    quarantined: Iterable[QuarantinedRow] = (),
) -> SegmentResult:
    """对一段记录执行两级门控，返回逐行判定、skip 记录与计数。

    ``scorer`` 注入的估算器若抛异常，整段降级为保留（degraded），不向上抛栈。
    """
    rows = list(records)
    q_rows = list(quarantined)
    degraded = False
    degraded_reason = ""

    if scorer is not None:
        try:
            computed = scorer(rows)
            scores = dict(computed)
        except Exception as exc:  # 失败不静默改数据：整段转 keep
            degraded = True
            degraded_reason = f"{type(exc).__name__}:{exc}"
            scores = {}
    elif scores is None:
        scores = score_success_rows(rows)

    score_map = dict(scores)

    # 段级 skip 判定：重排比足够 ⇒ 整段跳过；否则所有行冗余分都不足 ⇒ 整段跳过。
    segment_skip_reason = ""
    if reformat_ratio > fallback_ratio:
        segment_skip_reason = "reformat_ratio_sufficient"
    elif rows and not any(
        score_map.get(rec.source_line_no, 0.0) >= threshold
        for rec in rows
        if not retain_hard(rec)[0]
    ):
        segment_skip_reason = "low_redundancy"

    result = SegmentResult(segment_id=segment_id, quarantined=q_rows)
    if degraded:
        result.degraded_count = len(rows)

    for rec in rows:
        score = float(score_map.get(rec.source_line_no, 0.0))
        if degraded:
            decision = GateDecision(
                retain=True,
                offload=False,
                reason=f"skip:processing_degraded:{degraded_reason}",
                score=score,
                threshold=threshold,
                gate_reason=f"skip:processing_degraded:{degraded_reason}",
                skipped=True,
                degraded=True,
            )
        elif segment_skip_reason:
            hard, hit = retain_hard(rec)
            if hard:
                decision = GateDecision(
                    retain=True,
                    offload=False,
                    reason=hit,
                    score=score,
                    threshold=threshold,
                    gate_reason=hit,
                )
            else:
                decision = _skip_decision(rec, score, threshold, segment_skip_reason)
        else:
            decision = decide(
                rec,
                score,
                threshold,
                reformat_ratio=reformat_ratio,
                fallback_ratio=fallback_ratio,
            )
        result.decisions[rec.source_line_no] = decision

    if degraded:
        result.skips.append(
            make_skip(segment_id, "processing_degraded", 0.0, threshold)
        )
    elif segment_skip_reason:
        peak = max((float(v) for v in score_map.values()), default=0.0)
        result.skips.append(
            make_skip(segment_id, segment_skip_reason, peak, threshold)
        )

    if not result.identity_ok:
        raise CountIdentityError(
            result.total, result.kept, result.offloaded, result.quarantined_count
        )
    return result


def annotate_gate_reason(record: FlowRecord, decision: GateDecision) -> FlowRecord:
    """把命中判据写到记录的 ``gate_reason`` 字段（返回副本，不改原记录）。

    ``FlowRecord`` 是 frozen dataclass 且字段口径由模型层统一维护，这里用
    ``dataclasses.replace`` 加 ``object.__setattr__`` 附加一个只读旁路属性，
    不触碰模型层定义。
    """
    annotated = replace(record)
    object.__setattr__(annotated, "gate_reason", decision.gate_reason or decision.reason)
    return annotated


def verify_count_identity(
    total: int, kept: int, offloaded: int, quarantined: int
) -> bool:
    """校验计数恒等；不成立抛 ``CountIdentityError``（该批标记失败）。"""
    if total != kept + offloaded + quarantined:
        raise CountIdentityError(total, kept, offloaded, quarantined)
    return True


def count_identity_ok(total: int, kept: int, offloaded: int, quarantined: int) -> bool:
    """计数恒等的布尔版，不抛异常。"""
    return total == kept + offloaded + quarantined


def summarize_counts(results: Iterable[SegmentResult]) -> dict[str, int]:
    """汇总多段的计数（含恒等校验）。"""
    out = {
        "total": 0,
        "kept": 0,
        "offloaded": 0,
        "quarantined": 0,
        "degraded": 0,
        "skips": 0,
    }
    for res in results:
        out["total"] += res.total
        out["kept"] += res.kept
        out["offloaded"] += res.offloaded
        out["quarantined"] += res.quarantined_count
        out["degraded"] += res.degraded_count
        out["skips"] += len(res.skips)
    verify_count_identity(
        out["total"], out["kept"], out["offloaded"], out["quarantined"]
    )
    return out
