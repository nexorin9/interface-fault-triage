"""归并状态机 + 落单前人工确认闸（规则 R10）。

状态链（spec.md §5）：

    collected → merged_candidate → pending_manual_merge → confirmed
    → ticket_opened → vendor_ack

``pending_writeback`` 是回执失败旁支。程序与模型都不得自行把组推进到
``confirmed``；非法跃迁拒绝并写审计行，不静默忽略。迁移审计只增不改
（append-only JSONL），每次成功迁移写 ``(from, to, actor, ts, note)``。

本模块同时是确认闸的唯一代码落点：出站写单入口必须经
:func:`ensure_confirmed` / :func:`confirmed_only`，否则不得写 ITSM。
"""

from __future__ import annotations

import functools
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from ..models import GroupState, RootCauseGroup

__all__ = [
    "STATE_CHAIN",
    "TRANSITIONS",
    "DEFAULT_STATE_AUDIT",
    "InvalidTransitionError",
    "ConfirmGateError",
    "SENSITIVE_INTERFACE_PREFIXES",
    "transition",
    "confirm_group",
    "is_evidence_sensitive",
    "missing_trace_ids",
    "mark_evidence_insufficient",
    "mark_undecidable",
    "can_submit",
    "ensure_confirmed",
    "confirmed_only",
    "partition_confirmed",
]

STATE_CHAIN = (
    GroupState.COLLECTED,
    GroupState.MERGED_CANDIDATE,
    GroupState.PENDING_MANUAL_MERGE,
    GroupState.CONFIRMED,
    GroupState.TICKET_OPENED,
    GroupState.VENDOR_ACK,
)

# 合法后继表。pending_writeback 为回执失败旁支；vendor_ack 为终态。
TRANSITIONS: dict[GroupState, frozenset[GroupState]] = {
    GroupState.COLLECTED: frozenset(
        {GroupState.MERGED_CANDIDATE, GroupState.PENDING_MANUAL_MERGE}
    ),
    GroupState.MERGED_CANDIDATE: frozenset(
        {GroupState.PENDING_MANUAL_MERGE, GroupState.CONFIRMED}
    ),
    GroupState.PENDING_MANUAL_MERGE: frozenset(
        {GroupState.MERGED_CANDIDATE, GroupState.CONFIRMED}
    ),
    GroupState.CONFIRMED: frozenset(
        {GroupState.TICKET_OPENED, GroupState.PENDING_WRITEBACK}
    ),
    GroupState.PENDING_WRITEBACK: frozenset(
        {GroupState.TICKET_OPENED, GroupState.VENDOR_ACK}
    ),
    GroupState.TICKET_OPENED: frozenset(
        {GroupState.VENDOR_ACK, GroupState.PENDING_WRITEBACK}
    ),
    GroupState.VENDOR_ACK: frozenset(),
}

DEFAULT_STATE_AUDIT = Path("out/state_audit.jsonl")

# 结算 / 医保类接口白名单：缺 trace_id 即「证据不足」（国家医疗保障局令第2号
# 《医疗机构医疗保障定点管理暂行办法》第六条（五））。
SENSITIVE_INTERFACE_PREFIXES = ("HIS-002", "HIS-003", "医保", "结算")

# 这些 actor 一律不能把状态推进到 confirmed——唯一推进者是人工确认。
_NON_HUMAN_TOKENS = (
    "model", "gateway", "system", "auto", "deterministic",
    "program", "pipeline", "cli", "bot", "script", "engine",
)


class InvalidTransitionError(RuntimeError):
    """非法状态跃迁，带可读的当前状态与合法后继说明。"""

    def __init__(
        self,
        message: str,
        *,
        from_state: GroupState | None = None,
        to_state: GroupState | None = None,
    ) -> None:
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(message)


class ConfirmGateError(RuntimeError):
    """落单闸拒绝：写明当前状态与需要的人工动作。"""


def _as_state(value: GroupState | str) -> GroupState:
    if isinstance(value, GroupState):
        return value
    return GroupState(str(value))


def _is_human(actor: str) -> bool:
    text = str(actor or "").strip().lower().replace("_", "-")
    if not text:
        return False
    return not any(token in text for token in _NON_HUMAN_TOKENS)


def _append_audit(path: str | Path, record: dict) -> None:
    """只增不改地追加一条审计行。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def transition(
    group: RootCauseGroup,
    to: GroupState | str,
    actor: str,
    note: str = "",
    audit_path: str | Path | None = None,
) -> RootCauseGroup:
    """统一迁移入口：前置校验 → 写审计行 → 改状态。

    非法跃迁写 ``event="rejected"`` 审计行后抛 :class:`InvalidTransitionError`，
    不静默忽略、不修改 group.state。
    """
    from_state = _as_state(group.state)
    to_state = _as_state(to)
    target = Path(audit_path) if audit_path else DEFAULT_STATE_AUDIT
    record = {
        "event": "transition",
        "group_id": group.group_id,
        "from": from_state.value,
        "to": to_state.value,
        "actor": str(actor),
        "ts": datetime.now(timezone.utc).isoformat(),
        "note": note,
    }

    def reject(reason: str, message: str) -> None:
        _append_audit(target, {**record, "event": "rejected", "reason": reason})
        raise InvalidTransitionError(message, from_state=from_state, to_state=to_state)

    if from_state == to_state:
        reject(
            "same_state",
            f"状态无需迁移：{group.group_id} 已处于 {from_state.value}",
        )
    allowed = TRANSITIONS.get(from_state, frozenset())
    if to_state not in allowed:
        legal = ", ".join(sorted(s.value for s in allowed)) or "无（终态）"
        reject(
            "illegal_transition",
            f"非法状态跃迁：{from_state.value} → {to_state.value}；"
            f"当前状态 {from_state.value} 的合法后继为：{legal}",
        )
    if to_state is GroupState.CONFIRMED and not _is_human(actor):
        reject(
            "non_human_confirm",
            f"confirmed 只能由人工确认推进，actor={actor!r} 不是人工；"
            f"当前状态 {from_state.value}，需人工复核确认后再迁移",
        )
    if to_state is GroupState.VENDOR_ACK and not (group.incident_no or "").strip():
        reject(
            "missing_receipt",
            f"缺少回执（incident_no 为空），不能进入 vendor_ack；"
            f"当前状态 {from_state.value}，需先解析回执并回填 incident_no",
        )

    group.state = to_state
    _append_audit(target, record)
    return group


def confirm_group(
    group: RootCauseGroup,
    actor: str,
    note: str = "人工确认",
    audit_path: str | Path | None = None,
) -> RootCauseGroup:
    """人工确认入口：证据不足的组不得确认。"""
    if is_evidence_sensitive(group.interface_code) and missing_trace_ids(group):
        raise ConfirmGateError(
            "证据不足：结算/医保类接口缺 trace_id，需人工补齐证据后再确认"
        )
    return transition(
        group, GroupState.CONFIRMED, actor, note or "人工确认", audit_path=audit_path
    )


def is_evidence_sensitive(interface_code: str) -> bool:
    """是否命中结算 / 医保类接口白名单。"""
    code = (interface_code or "").strip()
    return any(code.startswith(prefix) for prefix in SENSITIVE_INTERFACE_PREFIXES)


def missing_trace_ids(group: RootCauseGroup) -> list:
    """组内缺 trace_id 的证据行。"""
    return [ref for ref in group.evidence_refs if not (ref.trace_id or "").strip()]


def _annotate(group: RootCauseGroup, marker: str) -> None:
    if marker not in group.rationale:
        group.rationale = (group.rationale + "；" if group.rationale else "") + marker


def mark_evidence_insufficient(
    group: RootCauseGroup, *, audit_path: str | Path | None = None
) -> bool:
    """结算 / 医保类接口缺 trace_id → 标「证据不足」，转待人工归并。

    返回是否命中证据不足。即使组被误置为 confirmed，落单闸也会再次拦截。
    """
    if not is_evidence_sensitive(group.interface_code) or not missing_trace_ids(group):
        return False
    marker = "证据不足：结算/医保类接口缺 trace_id，需人工补齐后再确认"
    _annotate(group, marker)
    group.evidence_insufficient = True
    if group.state in (GroupState.COLLECTED, GroupState.MERGED_CANDIDATE):
        transition(
            group,
            GroupState.PENDING_MANUAL_MERGE,
            actor="evidence-gate",
            note=marker,
            audit_path=audit_path,
        )
    return True


def mark_undecidable(
    group: RootCauseGroup, *, audit_path: str | Path | None = None
) -> RootCauseGroup:
    """语义拒判（undecidable）→ 待人工归并，单独列出、不混进已确认组。"""
    marker = "语义拒判（undecidable），转人工归并"
    _annotate(group, marker)
    if group.state in (GroupState.COLLECTED, GroupState.MERGED_CANDIDATE):
        transition(
            group,
            GroupState.PENDING_MANUAL_MERGE,
            actor="semantic-gateway",
            note=marker,
            audit_path=audit_path,
        )
    return group


def can_submit(group: RootCauseGroup) -> bool:
    """是否允许出站写 ITSM。"""
    try:
        ensure_confirmed(group)
    except ConfirmGateError:
        return False
    return True


def ensure_confirmed(group: RootCauseGroup) -> RootCauseGroup:
    """落单闸：未 confirmed 或证据不足一律拒绝，写明状态与人工动作。"""
    state = group.state
    if is_evidence_sensitive(group.interface_code) and (
        bool(getattr(group, "evidence_insufficient", False))
        or missing_trace_ids(group)
    ):
        raise ConfirmGateError(
            f"当前状态 {state.value}，证据不足：结算/医保类接口缺 trace_id，"
            "已标证据不足，需人工补齐证据并重新确认后才能写单"
        )
    if state != GroupState.CONFIRMED:
        raise ConfirmGateError(
            f"当前状态 {state.value}，未确认，不能写 ITSM；"
            f"需人工复核并确认（pending_manual_merge/merged_candidate → confirmed）后再提交"
        )
    return group


def confirmed_only(func: Callable) -> Callable:
    """装饰器：把确认闸放进写单入口内部，直接调用入口也绕不过去。"""

    @functools.wraps(func)
    def wrapper(group: RootCauseGroup, *args, **kwargs):
        ensure_confirmed(group)
        return func(group, *args, **kwargs)

    return wrapper


def partition_confirmed(
    groups: Iterable[RootCauseGroup],
) -> tuple[list[RootCauseGroup], list[RootCauseGroup]]:
    """分组：可写单（已确认且证据充分） vs 待人工归并/单独列出。"""
    confirmed: list[RootCauseGroup] = []
    pending: list[RootCauseGroup] = []
    for group in groups:
        (confirmed if can_submit(group) else pending).append(group)
    return confirmed, pending
