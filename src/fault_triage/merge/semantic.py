"""归并第 3 层：模型语义判定（规则 R5，``ai_role: assist``）。

模型只回答「这两组是不是同一个错法」，输出结构化判定。模型输出**只写
``attribution_draft`` 与 ``candidate_groups`` 两列**：不推进状态、不自动成组、
不开工单。人工确认是唯一推进者（规则 R10）。

状态约束的实现口径：本模块**从不修改** ``group.state``。``undecidable`` 与
低置信判定只进入 ``SemanticOutcome.needs_manual_merge`` 清单；真正把状态改为
``pending_manual_merge`` 的动作由调用方显式执行 ``mark_pending_manual_merge``
（与任务 25 的状态机对接）。

模型不可达 / 500 / schema 不符 ⇒ 退回 L1/L2 确定性结果，该组标「归因草稿未生成」，
不抛栈、不阻塞出包。

**本模块不 import ``model_gateway``**：网关通过注入的 ``complete_json`` 协议对象
传入，便于用 mock 隔离其它 agent 负责的网关实现。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import FlowRecord, GroupState, RootCauseGroup
from .normalize import normalize

__all__ = [
    "VERDICTS",
    "DEFAULT_CONFIDENCE_THRESHOLD",
    "MODEL_SCHEMA",
    "SemanticProtocolError",
    "SemanticVerdict",
    "SemanticOutcome",
    "representative_messages",
    "build_request",
    "parse_verdict",
    "apply_semantic",
    "mark_pending_manual_merge",
]

#: 模型判定枚举。
VERDICTS = frozenset({"same_root_cause", "different_root_cause", "undecidable"})

#: 低于此置信度一律转人工，不采信模型草稿。
DEFAULT_CONFIDENCE_THRESHOLD = 0.6

#: 请求中每组最多带几条代表性错误消息、单条最多多少字符。
MAX_REPRESENTATIVE_MESSAGES = 8
MAX_MESSAGE_CHARS = 512

MODEL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "group_id": {"type": "string"},
        "verdict": {"type": "string", "enum": sorted(VERDICTS)},
        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "canonical_signature": {"type": "string"},
        "rationale": {"type": "string"},
    },
    "required": [
        "group_id",
        "verdict",
        "confidence",
        "canonical_signature",
        "rationale",
    ],
    "additionalProperties": False,
}


class ModelGatewayLike(Protocol):
    """业务层只依赖这一个动词；真实网关由调用方注入。"""

    def complete_json(
        self, messages: Sequence[dict[str, Any]], schema: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


class SemanticProtocolError(ValueError):
    """模型输出不符合结构化协议：按协议错误处理，不推进任何状态。"""


@dataclass(frozen=True)
class SemanticVerdict:
    """一条结构化判定。"""

    group_id: str
    verdict: str
    confidence: float
    canonical_signature: str
    rationale: str


@dataclass(frozen=True)
class SemanticOutcome:
    """一次语义判定的汇总。"""

    results: dict[str, SemanticVerdict] = field(default_factory=dict)
    needs_manual_merge: list[str] = field(default_factory=list)
    degraded_group_ids: list[str] = field(default_factory=list)
    candidate_groups: dict[str, list[str]] = field(default_factory=dict)


def representative_messages(
    records: Iterable[FlowRecord],
    *,
    limit: int = MAX_REPRESENTATIVE_MESSAGES,
    max_chars: int = MAX_MESSAGE_CHARS,
) -> list[str]:
    """组内代表性错误消息：按行号排序，≤8 条，单条截断到 512 字符。"""
    messages: list[str] = []
    for rec in sorted(records, key=lambda r: r.source_line_no):
        if len(messages) >= limit:
            break
        text = rec.error_message or rec.raw_text or ""
        messages.append(text[:max_chars])
    return messages


def _evidence_records(group: RootCauseGroup, records: Iterable[FlowRecord]) -> list[FlowRecord]:
    by_line = {rec.source_line_no: rec for rec in records}
    found = [by_line[ref.log_line] for ref in group.evidence_refs if ref.log_line in by_line]
    if found:
        return found
    # 证据引用尚未落盘时退回同接口记录，保证请求仍可组装。
    return [rec for rec in records if rec.interface_code == group.interface_code]


def build_request(
    group: RootCauseGroup,
    records: Iterable[FlowRecord],
    *,
    limit: int = MAX_REPRESENTATIVE_MESSAGES,
    max_chars: int = MAX_MESSAGE_CHARS,
) -> list[dict[str, Any]]:
    """组装结构化请求：代表性消息 + 候选错误码集 + 归一模板串。"""
    rows = _evidence_records(group, records)
    messages = representative_messages(rows, limit=limit, max_chars=max_chars)
    codes = sorted({rec.error_code for rec in rows if rec.error_code})
    if not codes and group.error_code:
        codes = [group.error_code]
    template = (
        normalize(rows[0].error_message or rows[0].raw_text).template
        if rows
        else normalize(group.rationale).template
    )
    payload = {
        "group_id": group.group_id,
        "interface_code": group.interface_code,
        "error_codes": codes,
        "template": template,
        "representative_messages": messages,
    }
    return [
        {
            "role": "system",
            "content": (
                "你是接口故障归因助手。判断给定候选组内各条错误是否为同一根因。"
                "只输出结构化 JSON：group_id/verdict/confidence/canonical_signature/rationale。"
                "verdict 取 same_root_cause|different_root_cause|undecidable；"
                "证据不足时必须判 undecidable。不得输出额外字段。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, sort_keys=True),
        },
    ]


def parse_verdict(
    payload: Mapping[str, Any],
    *,
    expected_group_id: str = "",
) -> SemanticVerdict:
    """校验并解析模型的结构化输出；不合 schema 抛协议错误。"""
    if not isinstance(payload, Mapping):
        raise SemanticProtocolError(f"模型输出必须是 JSON 对象，收到 {type(payload).__name__}")

    missing = [key for key in MODEL_SCHEMA["required"] if key not in payload]
    if missing:
        raise SemanticProtocolError(f"模型输出缺字段：{', '.join(missing)}")

    verdict = payload["verdict"]
    if verdict not in VERDICTS:
        raise SemanticProtocolError(f"模型输出 verdict 非法：{verdict!r}")

    confidence = payload["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise SemanticProtocolError(f"模型输出 confidence 必须是数字，收到 {confidence!r}")
    confidence = float(confidence)
    if not 0.0 <= confidence <= 1.0:
        raise SemanticProtocolError(f"模型输出 confidence 越界：{confidence}")

    for key in ("group_id", "canonical_signature", "rationale"):
        if not isinstance(payload[key], str):
            raise SemanticProtocolError(f"模型输出 {key} 必须是字符串")

    if expected_group_id and payload["group_id"] != expected_group_id:
        raise SemanticProtocolError(
            f"模型输出 group_id={payload['group_id']!r} 与请求的 {expected_group_id!r} 不一致"
        )

    return SemanticVerdict(
        group_id=payload["group_id"],
        verdict=verdict,
        confidence=confidence,
        canonical_signature=payload["canonical_signature"],
        rationale=payload["rationale"],
    )


def apply_semantic(
    groups: Iterable[RootCauseGroup],
    gateway: ModelGatewayLike,
    records: Iterable[FlowRecord] = (),
    *,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    limit: int = MAX_REPRESENTATIVE_MESSAGES,
    max_chars: int = MAX_MESSAGE_CHARS,
) -> SemanticOutcome:
    """逐组调用模型并只写草稿列与候选分组列。

    任何异常（含模型 500 / 超时 / schema 不符）都按降级处理：该组进
    ``degraded_group_ids`` 与 ``needs_manual_merge``，草稿标「归因草稿未生成」，
    退回 L1/L2 结果，不抛栈、不阻塞出包。
    """
    record_list = list(records)
    group_list = list(groups)
    outcome = SemanticOutcome()
    states_before = {g.group_id: g.state for g in group_list}

    for group in group_list:
        try:
            messages = build_request(group, record_list, limit=limit, max_chars=max_chars)
            raw = gateway.complete_json(messages, MODEL_SCHEMA)
            verdict = parse_verdict(raw, expected_group_id=group.group_id)
        except Exception as exc:  # 模型不可达 / 非 200 / schema 不符 ⇒ 确定性降级
            group.attribution_draft = "归因草稿未生成（模型不可达，已退回 L1/L2 确定性归并）"
            group.candidate_groups = [group.group_id]
            outcome.degraded_group_ids.append(group.group_id)
            outcome.needs_manual_merge.append(group.group_id)
            outcome.candidate_groups[group.group_id] = [group.group_id]
            continue

        group.attribution_draft = verdict.rationale
        group.candidate_groups = (
            [verdict.canonical_signature]
            if verdict.verdict == "same_root_cause"
            else [group.group_id]
        )
        outcome.results[group.group_id] = verdict
        outcome.candidate_groups[group.group_id] = list(group.candidate_groups)
        if verdict.verdict != "same_root_cause" or verdict.confidence < confidence_threshold:
            outcome.needs_manual_merge.append(group.group_id)

    # 硬约束：语义层不得修改 group.state。
    for group in group_list:
        if group.state is not states_before[group.group_id]:
            group.state = states_before[group.group_id]
            raise RuntimeError(f"语义层不得修改 group.state：{group.group_id}")
    return outcome


def mark_pending_manual_merge(
    groups: Iterable[RootCauseGroup], group_ids: Iterable[str]
) -> int:
    """由调用方显式执行的待人工归并标记（语义层自身不改状态）。"""
    wanted = set(group_ids)
    count = 0
    for group in groups:
        if group.group_id in wanted:
            group.state = GroupState.PENDING_MANUAL_MERGE
            count += 1
    return count
