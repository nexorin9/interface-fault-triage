"""ITSM 出站写单：真实 HTTP POST + 幂等 + 回执解析 + 失败恢复。

协议见 round 根 ``spec.md`` §6：

* ``POST {ITSM_BASE_URL}/api/v1/incidents``
* ``Authorization: Bearer $ITSM_TOKEN``，``Idempotency-Key: sha256(...)``
* body 字段严格按规范组装；回执 ``{incident_no, state, accepted_at}``
  三字段齐全且类型正确才算成功。

凭据只在调用时从环境变量读（``config.get``），不落盘、不进日志、不进包。
替身只出现在测试数据层；产品代码默认指向真实端点。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Optional

import requests

from .. import config
from ..errors import ErrorSpec
from ..ledger import AuditLog, utc_now
from ..models import GroupState, RootCauseGroup

__all__ = [
    "ITSM_ERRORS",
    "ItsmError",
    "ConfirmationRequiredError",
    "Receipt",
    "SubmitResult",
    "parse_receipt",
    "idempotency_key_for",
    "IdempotencyLedger",
    "PAYLOAD_FIELDS",
    "build_payload",
    "validate_payload",
    "request_body_summary",
    "ItSMClient",
    "ItsmClient",
    "ITSMClient",
]

#: 出站错误码：连接失败 / 401 / 其它 4xx / 5xx / 响应不合 schema 各自可分辨。
ITSM_ERRORS: dict[str, ErrorSpec] = {
    "itsm.connect_failed": ErrorSpec(
        "itsm.connect_failed", "ITSM 连接失败",
        "①确认 ITSM_BASE_URL 可达 ②检查网络/白名单 ③确认超时设置", False),
    "itsm.auth_failed": ErrorSpec(
        "itsm.auth_failed", "ITSM 鉴权失败（401）",
        "①确认 ITSM_TOKEN 未过期 ②核对 Bearer 头 ③联系管理员续期", False),
    "itsm.client_error": ErrorSpec(
        "itsm.client_error", "ITSM 请求被拒（4xx，不重试）",
        "①核对请求体字段与取值 ②确认接口路径 ③按提示修正后重跑", False),
    "itsm.server_error": ErrorSpec(
        "itsm.server_error", "ITSM 服务端错误（5xx）",
        "①确认厂商侧状态 ②等待后重跑（最多退避 2 次） ③仍失败转人工", False),
    "itsm.bad_response": ErrorSpec(
        "itsm.bad_response", "ITSM 响应状态或格式异常",
        "①核对 HTTP 状态码 ②确认响应为 JSON ③不把异常响应当成功", False),
    "itsm.receipt_mismatch": ErrorSpec(
        "itsm.receipt_mismatch", "ITSM 回执字段不符",
        "①核对 incident_no/state/accepted_at 三字段 ②已置 pending_writeback ③等人工处理", False),
    "itsm.payload_invalid": ErrorSpec(
        "itsm.payload_invalid", "出站请求体字段不全",
        "①核对 spec.md §6 字段规范 ②检查 evidence_refs 四元组 ③修正后重跑", False),
    "itsm.confirmation_required": ErrorSpec(
        "itsm.confirmation_required", "根因组未人工确认，拒绝写单",
        "①人工确认该组到 confirmed ②再执行出站写单（闸门不可绕过）", False),
}


def _excerpt(value: Any) -> str:
    """响应体前 200 字（脱敏后），供审计行留痕。"""
    try:
        text = value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False, default=str
        )
    except (TypeError, ValueError):
        text = str(value)
    return config.redact(text)[:200]


class ItsmError(RuntimeError):
    """带可分辨错误码的出站异常。凭据明文一律不进 message。"""

    def __init__(self, code: str, detail: str = "", response_excerpt: str = "") -> None:
        self.code = code
        self.detail = detail
        self.response_excerpt = response_excerpt
        spec = ITSM_ERRORS.get(code)
        zh = spec.zh if spec else code
        msg = f"[{code}] {zh}"
        if detail:
            msg += f"：{config.redact(detail)}"
        super().__init__(msg)


class ConfirmationRequiredError(ItsmError):
    """未确认组写单：当前状态 + 需要的人工动作都写清。"""

    def __init__(self, group_id: str, state: str) -> None:
        super().__init__(
            "itsm.confirmation_required",
            f"组 {group_id} 当前状态 {state!r}，需人工确认到 confirmed 后才允许出站写单",
        )
        self.group_id = group_id
        self.state = state


@dataclass(frozen=True)
class Receipt:
    """合法回执：三字段齐全且类型正确。"""

    incident_no: str
    state: str
    accepted_at: str
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass
class SubmitResult:
    """出站编排结果：业务失败不抛栈，状态与错误都在这里可查。"""

    ok: bool
    receipt: Optional[Receipt] = None
    error: Optional[ItsmError] = None
    state: Optional[GroupState] = None
    incident_no: str = ""
    skipped: bool = False  # 幂等命中，未发 POST


def parse_receipt(data: Any) -> Receipt:
    """校验回执 schema；字段缺失或类型不符抛 ``itsm.receipt_mismatch``。"""
    if not isinstance(data, dict):
        raise ItsmError(
            "itsm.receipt_mismatch", "回执不是 JSON 对象", response_excerpt=_excerpt(data)
        )
    for key in ("incident_no", "state", "accepted_at"):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ItsmError(
                "itsm.receipt_mismatch",
                f"回执字段 {key} 缺失、为空或类型不符（需非空字符串）",
                response_excerpt=_excerpt(data),
            )
    if data["state"] not in ("created", "merged"):
        raise ItsmError(
            "itsm.receipt_mismatch",
            f"回执 state 取值非法：{data['state']!r}（应为 created/merged）",
            response_excerpt=_excerpt(data),
        )
    return Receipt(
        incident_no=data["incident_no"],
        state=data["state"],
        accepted_at=data["accepted_at"],
        raw=dict(data),
    )


def idempotency_key_for(
    interface_code: str, window_start: str, window_end: str, group_fp: str
) -> str:
    """幂等键 = ``sha256(interface_code|window_start|window_end|group_fp)``（规则 R7）。"""
    raw = f"{interface_code}|{window_start}|{window_end}|{group_fp}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class IdempotencyLedger:
    """本地幂等台账：内存 + 可选 JSON 文件持久化。

    命中即跳过 POST 并回填 incident_no。文件写入用「临时文件 + 原子替换」，
    并发下由锁串行化，不会写出半个 JSON。
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] = {}
        if self.path is not None and self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
            raw = data.get("entries", data) if isinstance(data, dict) else {}
            if isinstance(raw, dict):
                self._entries = {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}

    def get(self, key: str) -> Optional[dict[str, Any]]:
        with self._lock:
            entry = self._entries.get(key)
            return dict(entry) if entry is not None else None

    def record(
        self,
        key: str,
        receipt: Receipt | Mapping[str, Any],
        **extra: Any,
    ) -> dict[str, Any]:
        value = receipt.raw if isinstance(receipt, Receipt) else dict(receipt)
        entry: dict[str, Any] = {
            "incident_no": str(value.get("incident_no", "")),
            "state": str(value.get("state", "")),
            "accepted_at": str(value.get("accepted_at", "")),
            "recorded_at": utc_now(),
        }
        entry.update(extra)
        with self._lock:
            self._entries[key] = entry
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(
                    json.dumps({"entries": self._entries}, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                tmp.replace(self.path)
        return dict(entry)

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def __len__(self) -> int:
        return len(self._entries)


#: spec.md §6 的请求体字段规范（顺序即文档顺序）。
PAYLOAD_FIELDS = (
    "title",
    "category",
    "severity",
    "interface_code",
    "window_start",
    "window_end",
    "root_cause_group",
    "evidence_refs",
    "evidence_pack_path",
    "submitted_by",
    "status",
)

_EVIDENCE_REF_FIELDS = ("trace_id", "log_line", "log_offset", "cache_key")


def build_payload(
    group: RootCauseGroup,
    *,
    evidence_pack_path: str = "",
    submitted_by: str = "",
    severity: str = "high",
) -> dict[str, Any]:
    """从根因组组装规范请求体；evidence_refs 每条带四元组。"""
    refs = [
        {
            "trace_id": str(ref.trace_id),
            "log_line": int(ref.log_line),
            "log_offset": int(ref.log_offset),
            "cache_key": str(ref.cache_key),
        }
        for ref in group.evidence_refs
    ]
    return {
        "title": f"接口故障取证单 / {group.interface_code} / {group.window_start}",
        "category": "interface_fault",
        "severity": severity,
        "interface_code": str(group.interface_code),
        "window_start": str(group.window_start),
        "window_end": str(group.window_end),
        "root_cause_group": str(group.group_id),
        "evidence_refs": refs,
        "evidence_pack_path": str(evidence_pack_path),
        "submitted_by": str(submitted_by),
        "status": "submitted",
    }


def validate_payload(payload: Mapping[str, Any]) -> None:
    """请求体缺字段 / evidence_refs 四元组不全时显式报错，不当成功。"""
    missing = [name for name in PAYLOAD_FIELDS if name not in payload]
    if missing:
        raise ItsmError("itsm.payload_invalid", f"请求体缺字段：{', '.join(missing)}")
    refs = payload.get("evidence_refs")
    if not isinstance(refs, list):
        raise ItsmError("itsm.payload_invalid", "evidence_refs 必须是数组")
    for index, ref in enumerate(refs):
        if not isinstance(ref, Mapping):
            raise ItsmError("itsm.payload_invalid", f"evidence_refs[{index}] 不是对象")
        absent = [name for name in _EVIDENCE_REF_FIELDS if name not in ref]
        if absent:
            raise ItsmError(
                "itsm.payload_invalid",
                f"evidence_refs[{index}] 缺字段：{', '.join(absent)}",
            )


def request_body_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    """请求体摘要：sha256 + 长度 + 前 200 字，写审计行但不泄露凭据。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return {
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "length": len(raw),
        "excerpt": config.redact(raw)[:200],
    }


def _state_value(state: Any) -> str:
    return state.value if isinstance(state, Enum) else str(state)


class ItSMClient:
    """ITSM 客户端：协议调用 + 幂等编排 + 回执 / 失败恢复。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        idempotency_ledger: IdempotencyLedger | None = None,
        ledger_path: str | Path | None = None,
        audit_log: AuditLog | None = None,
        audit_path: str | Path | None = None,
        max_retries: int = 2,
        retry_base_seconds: float = 0.05,
        request_timeout: float = 10.0,
        sleep: Any = None,
        session: Any = None,
    ) -> None:
        self.base_url = base_url
        self.token = token
        self.ledger = idempotency_ledger or IdempotencyLedger(ledger_path)
        self.audit = audit_log or (AuditLog(audit_path) if audit_path is not None else None)
        self.max_retries = max(0, int(max_retries))
        self.retry_base_seconds = float(retry_base_seconds)
        self.request_timeout = float(request_timeout)
        self._sleep = sleep or time.sleep
        self._session = session or requests
        self._lock = threading.Lock()

    # -- 凭据：调用时才读，不缓存、不落盘 ---------------------------------
    def _credentials(self) -> tuple[str, str]:
        base = self.base_url or config.get("ITSM_BASE_URL", command="outbound")
        token = self.token or config.get("ITSM_TOKEN", command="outbound")
        return base, token

    def _audit(self, action: str, obj: str, **fields: Any) -> None:
        if self.audit is not None:
            self.audit.append(action, obj, **fields)

    # -- 协议层 ------------------------------------------------------------
    def submit_incident(
        self,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
        group: RootCauseGroup | None = None,
    ) -> Receipt:
        """发真实 HTTP POST；成功返回校验通过的回执，失败抛可分辨 ItsmError。

        网络异常与 5xx 指数退避最多 2 次；401 / 其它 4xx 不重试；响应不合
        schema 不当成功。
        """
        if group is not None:
            self.require_confirmed(group)
        validate_payload(payload)
        # 键取自身份字段；group_fp 是内部辅助字段，算完键就从请求体剔除。
        key = idempotency_key or idempotency_key_for(
            str(payload.get("interface_code", "")),
            str(payload.get("window_start", "")),
            str(payload.get("window_end", "")),
            str(payload.get("group_fp") or payload.get("root_cause_group", "")),
        )
        body = dict(payload)
        body.pop("group_fp", None)
        base, token = self._credentials()
        url = base.rstrip("/") + "/api/v1/incidents"
        headers = {
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": key,
            "Content-Type": "application/json",
        }
        last_excerpt = ""
        for attempt in range(self.max_retries + 1):
            try:
                response = self._session.post(
                    url, json=body, headers=headers, timeout=self.request_timeout
                )
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    self._sleep(self.retry_base_seconds * (2 ** attempt))
                    continue
                raise ItsmError(
                    "itsm.connect_failed", f"网络异常：{type(exc).__name__}"
                ) from exc

            status = getattr(response, "status_code", 0)
            raw_body = getattr(response, "text", "") or ""
            last_excerpt = _excerpt(raw_body)
            if status == 401:
                raise ItsmError("itsm.auth_failed", "HTTP 401", response_excerpt=last_excerpt)
            if 400 <= status < 500:
                raise ItsmError(
                    "itsm.client_error", f"HTTP {status}", response_excerpt=last_excerpt
                )
            if status >= 500:
                if attempt < self.max_retries:
                    self._sleep(self.retry_base_seconds * (2 ** attempt))
                    continue
                raise ItsmError(
                    "itsm.server_error", f"HTTP {status}", response_excerpt=last_excerpt
                )
            if not (200 <= status < 300):
                raise ItsmError(
                    "itsm.bad_response", f"HTTP {status}", response_excerpt=last_excerpt
                )
            try:
                data = response.json()
            except ValueError as exc:
                raise ItsmError(
                    "itsm.receipt_mismatch", "响应体不是合法 JSON",
                    response_excerpt=last_excerpt,
                ) from exc
            return parse_receipt(data)
        # 循环只会在重试耗尽时走到这里（防御性，理论不可达）
        raise ItsmError(
            "itsm.server_error", "重试耗尽", response_excerpt=last_excerpt
        )

    # -- 确认闸（任务 26 的不可绕过入口） ----------------------------------
    @staticmethod
    def require_confirmed(group: RootCauseGroup) -> None:
        """非 confirmed 组一律拒绝写单，并写明当前状态与需要的人工动作。"""
        state = _state_value(group.state)
        if state != GroupState.CONFIRMED.value:
            raise ConfirmationRequiredError(str(group.group_id), state)

    # -- 编排层 ------------------------------------------------------------
    def _writeback_failed(
        self,
        group: RootCauseGroup,
        payload: Mapping[str, Any],
        error: ItsmError,
        key: str,
    ) -> None:
        """回执不符 / 重试耗尽：置 pending_writeback，写只增不改审计行。"""
        from_state = _state_value(group.state)
        group.state = GroupState.PENDING_WRITEBACK
        self._audit(
            "writeback_failed",
            str(group.group_id),
            from_state=from_state,
            to_state=GroupState.PENDING_WRITEBACK.value,
            note=f"{error.code}: {error.detail}",
            idempotency_key=key,
            request_body=request_body_summary(payload),
            response_excerpt=error.response_excerpt or error.detail[:200],
        )

    def submit_group(
        self,
        group: RootCauseGroup,
        *,
        evidence_pack_path: str = "",
        submitted_by: str = "",
        severity: str = "high",
    ) -> SubmitResult:
        """确认闸 → 幂等检查 → POST → 回执 → 状态推进 / 失败恢复。

        同键并发由实例锁 + 台账二次检查保证只发一次；业务失败返回
        ``SubmitResult(ok=False)`` 而不抛栈，状态停在 pending_writeback。
        """
        self.require_confirmed(group)
        payload = build_payload(
            group,
            evidence_pack_path=evidence_pack_path,
            submitted_by=submitted_by,
            severity=severity,
        )
        key = group.idempotency_key or idempotency_key_for(
            group.interface_code, group.window_start, group.window_end, group.group_fp
        )
        group.idempotency_key = key

        with self._lock:
            hit = self.ledger.get(key)
            if hit is not None:
                incident_no = str(hit.get("incident_no", ""))
                group.incident_no = incident_no
                from_state = _state_value(group.state)
                group.state = GroupState.TICKET_OPENED
                self._audit(
                    "idempotency_hit",
                    str(group.group_id),
                    from_state=from_state,
                    to_state=GroupState.TICKET_OPENED.value,
                    note="幂等台账命中：跳过 POST，回填已有 incident_no",
                    idempotency_key=key,
                    incident_no=incident_no,
                )
                receipt = Receipt(
                    incident_no=incident_no,
                    state=str(hit.get("state", "created")),
                    accepted_at=str(hit.get("accepted_at", "")),
                    raw=dict(hit),
                )
                return SubmitResult(
                    ok=True, receipt=receipt, state=group.state,
                    incident_no=incident_no, skipped=True,
                )

            try:
                receipt = self.submit_incident(payload, idempotency_key=key)
            except ItsmError as exc:
                self._writeback_failed(group, payload, exc, key)
                return SubmitResult(
                    ok=False, error=exc, state=group.state,
                    incident_no=group.incident_no,
                )

            self.ledger.record(key, receipt, group_id=str(group.group_id))
            from_state = _state_value(group.state)
            group.incident_no = receipt.incident_no
            group.state = GroupState.TICKET_OPENED
            self._audit(
                "outbound_submit",
                str(group.group_id),
                from_state=from_state,
                to_state=GroupState.TICKET_OPENED.value,
                note="出站写单成功",
                idempotency_key=key,
                incident_no=receipt.incident_no,
                request_body=request_body_summary(payload),
            )
            group.state = GroupState.VENDOR_ACK
            self._audit(
                "receipt_accepted",
                str(group.group_id),
                from_state=GroupState.TICKET_OPENED.value,
                to_state=GroupState.VENDOR_ACK.value,
                note=f"回执 state={receipt.state}",
                idempotency_key=key,
                incident_no=receipt.incident_no,
                response_excerpt=_excerpt(receipt.raw),
            )
            return SubmitResult(
                ok=True, receipt=receipt, state=group.state,
                incident_no=receipt.incident_no,
            )


# 兼容不同调用方对类名的大小写写法（同一个实现，不是三个客户端）。
ItsmClient = ItSMClient
ITSMClient = ItSMClient
