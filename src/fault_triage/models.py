"""内部数据模型。

三种取数形态（文件投递 / 只读 SQL 视图 / 正式接口）必须产出**同一个**
``FlowRecord`` 形状，后续判定内核与取证包导出只认这一个结构。

字段口径见 round 根 ``spec.md`` §2。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

__all__ = [
    "StatusKind",
    "GroupState",
    "FlowRecord",
    "RootCauseGroup",
    "EvidenceRef",
    "QuarantinedRow",
    "sha256_hex",
    "cache_key_for",
]


def sha256_hex(payload: bytes) -> str:
    """原文指纹。人工可用 ``sha256sum`` 复算同一份字节。"""
    return hashlib.sha256(payload).hexdigest()


def cache_key_for(payload: bytes) -> str:
    """取回键 = ``sha256:`` + 指纹。

    源产品用 blake3 做 CCR 取回键（``crates/headroom-core/src/ccr/mod.rs:93``）。
    本轮换成 sha256：等保审计要与 ``sha256sum`` 互验，且部分国产化环境没有 blake3。
    """
    return "sha256:" + sha256_hex(payload)


class StatusKind(str, Enum):
    """入站统一后的状态语义。"""

    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"


class GroupState(str, Enum):
    """根因组状态。

    规范链（spec.md §5）：``collected → merged_candidate → pending_manual_merge
    → confirmed → ticket_opened → vendor_ack``。

    ``pending_writeback`` 是落单写回失败时的旁支状态：``confirmed`` 之后回执
    不符时落在这里，**不**推进到 ``vendor_ack``（任务 41 展开）。
    """

    COLLECTED = "collected"
    MERGED_CANDIDATE = "merged_candidate"
    PENDING_MANUAL_MERGE = "pending_manual_merge"
    CONFIRMED = "confirmed"
    PENDING_WRITEBACK = "pending_writeback"
    TICKET_OPENED = "ticket_opened"
    VENDOR_ACK = "vendor_ack"


@dataclass(frozen=True)
class FlowRecord:
    """一条接口调用流水（三种取数形态产出同一形状）。"""

    ts: str                      # 归一后的调用时刻（UTC ISO8601）
    interface_code: str
    direction: str               # INBOUND / OUTBOUND
    status: str                  # 各家原值：200 / ERROR / TIMEOUT / 500 …
    status_kind: StatusKind      # 归一后的语义
    status_code: int             # 可解析的数字状态码；不可解析为 -1
    latency_ms: Optional[int]    # 归一为毫秒
    raw_status: str              # 原值
    raw_latency: str             # 原值
    raw_unit: str                # 原单位：ms / s / 空
    error_code: str
    error_message: str
    trace_id: str
    raw_ref: str
    raw_sha256: str              # 原文指纹（与取回键同源）
    source_line_no: int          # 源文件物理行号（1 起）
    source_byte_offset: int      # 源文件字节偏移（原始文件口径）
    source_kind: str             # file_drop_csv / file_drop_jsonl / db_view / http_api
    adapter: str                 # adapter 名
    raw_text: str                # 逐字原文（入原文库，按取回键取回的就是它）

    @property
    def is_fault(self) -> bool:
        """是否异常行（错误 / 超时）。"""
        return self.status_kind in (StatusKind.ERROR, StatusKind.TIMEOUT)

    @property
    def cache_key(self) -> str:
        """该行原文的取回键。"""
        return cache_key_for(self.raw_text.encode("utf-8"))


@dataclass(frozen=True)
class EvidenceRef:
    """证据三元组：行号 + 原文指纹 + 取回键，逐字回指源行。"""

    trace_id: str
    log_line: int                # 源文件行号
    log_offset: int              # 源文件字节偏移
    cache_key: str
    raw_sha256: str


@dataclass
class RootCauseGroup:
    """一个候选根因组。"""

    group_id: str
    interface_code: str
    error_code: str
    group_fp: str                # sha256(interface_code|error_code)
    state: GroupState
    window_start: str
    window_end: str
    rationale: str = ""
    attribution_draft: str = ""  # 归因草稿（只由人工/模型草稿填，不由模型推进状态）
    cross_code: bool = False     # 跨错误码合并标记（L2 才可能为 True）
    evidence_refs: list[EvidenceRef] = field(default_factory=list)
    incident_no: str = ""
    idempotency_key: str = ""

    @property
    def evidence_count(self) -> int:
        return len(self.evidence_refs)


@dataclass(frozen=True)
class QuarantinedRow:
    """脏行 / 截断行：解析失败即隔离，**零丢弃**（规则 R6）。"""

    source_line_no: int
    reason: str
    raw_line: str
