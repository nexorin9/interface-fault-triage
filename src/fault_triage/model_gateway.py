"""模型网关：全项目唯一的 OpenAI-compatible 模型入口（``ai_role: assist``）。

纪律（round 根 ``spec.md`` §8）：

- 业务层不得 import 厂商 SDK，一律走 :meth:`ModelGateway.complete_json`；
- 端点 / 凭据 / 模型名 / 超时四项全部经 :mod:`fault_triage.config` 从环境变量读取；
- 结构化输出按 schema 校验，字段缺失或类型不符按**协议错误**处理，网关不碰任何业务状态；
- 超时 / 非 200 / schema 不符各指数退避 ≤2 次，仍失败按「模型不可达」降级：
  写成人话，标组为待人工归并，不自动开工单、不阻塞出包；
- 每次调用（含失败重试）都落一条可审计元数据到 ``out/<批次>/model_calls.jsonl``。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse

import requests

from . import config
from .config import ConfigError
from .models import GroupState, RootCauseGroup, sha256_hex

__all__ = [
    "ModelGateway",
    "ModelConfig",
    "ModelProtocolError",
    "SchemaValidationError",
    "ModelUnreachable",
    "UNREACHABLE_MESSAGE",
    "AUDIT_FIELDS",
    "validate_schema",
    "write_model_call",
    "model_calls_path",
    "mark_unreachable",
]

UNREACHABLE_MESSAGE = "模型服务不可达，已退回确定性归并"
DEFAULT_MAX_ATTEMPTS = 3          # 首次 + 退避重试 ≤2 次
DEFAULT_BACKOFF_SECONDS = 0.5     # 退避序列 0.5s / 1.0s（测试可注入 sleep）
AUDIT_FIELDS = (
    "model",
    "base_url_host",
    "request_id",
    "prompt_sha256",
    "prompt_tokens",
    "completion_tokens",
    "latency_ms",
    "verdict",
)


class ModelProtocolError(RuntimeError):
    """协议层错误：响应不合协议、schema 不符或传输失败。不推进业务状态。"""

    def __init__(self, message: str, *, reason: str = "", attempts: int = 0) -> None:
        self.reason = reason
        self.attempts = attempts
        super().__init__(message)


class SchemaValidationError(ModelProtocolError):
    """结构化输出缺字段 / 类型不符。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason="schema_mismatch")


class ModelUnreachable(ModelProtocolError):
    """退避耗尽后的策略性降级：人话提示，不甩异常栈。"""

    def __init__(self, message: str, *, reason: str = "", attempts: int = 0) -> None:
        super().__init__(message, reason=reason, attempts=attempts)


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    api_key: str
    model: str
    timeout: float


def _load_config(command: str = "merge-semantic") -> ModelConfig:
    """从环境变量读四个配置项；缺项汇总为可读的 :class:`ConfigError`。"""
    values: dict[str, str] = {}
    missing: list[str] = []
    for name in ("MODEL_BASE_URL", "MODEL_API_KEY", "MODEL_NAME"):
        try:
            values[name] = config.get(name, command=command)
        except ConfigError as exc:
            missing.extend(exc.missing or [name])
    if missing:
        raise ConfigError(sorted(set(missing)), command)

    raw_timeout = config.get("MODEL_TIMEOUT_SECONDS", command=command)
    try:
        timeout = float(raw_timeout)
    except (TypeError, ValueError):
        raise ConfigError(["MODEL_TIMEOUT_SECONDS"], command) from None
    if timeout <= 0:
        raise ConfigError(["MODEL_TIMEOUT_SECONDS"], command)

    return ModelConfig(
        base_url=values["MODEL_BASE_URL"].rstrip("/"),
        api_key=values["MODEL_API_KEY"],
        model=values["MODEL_NAME"],
        timeout=timeout,
    )


def _canonical_prompt(messages: Sequence[Mapping[str, Any]]) -> bytes:
    """prompt 指纹取稳定序列化：同一组 messages 必得同一 sha256。"""
    return json.dumps(
        list(messages), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def model_calls_path(batch_id: str, out_root: str | Path = "out") -> Path:
    """批次模型调用留痕文件路径。"""
    return Path(out_root) / batch_id / "model_calls.jsonl"


def write_model_call(path: str | Path, meta: Mapping[str, Any]) -> Path:
    """追加一条模型调用审计行；父目录不存在时创建。

    只写 :data:`AUDIT_FIELDS` 约定字段（外加 ts/attempt 等元信息），
    不写请求头、凭据或原始响应体——凭据明文永远不进产物。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {}
    for key in AUDIT_FIELDS:
        record[key] = meta.get(key, 0 if key.endswith(("tokens", "ms")) else "")
    for key, value in meta.items():
        if key not in record:
            record[key] = value
    record.setdefault("ts", datetime.now(timezone.utc).isoformat())
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return target


_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def validate_schema(value: Any, schema: Mapping[str, Any], path: str = "value") -> None:
    """校验 JSON Schema 的常用子集：type / required / properties / enum / items。

    校验失败抛 :class:`SchemaValidationError`（协议错误）：字段缺失与类型不符
    都要可读，且绝不推进任何业务状态。
    """
    if not isinstance(schema, Mapping):
        raise SchemaValidationError(f"模型输出 schema 非法：{path} 的 schema 不是对象")

    expected = schema.get("type")
    if expected is not None:
        check = _TYPE_CHECKS.get(str(expected))
        if check is None:
            raise SchemaValidationError(f"模型输出 schema 含未知类型：{expected}")
        if not check(value):
            raise SchemaValidationError(
                f"模型输出字段 {path} 类型不符：期望 {expected}，实际 {type(value).__name__}"
            )

    if "enum" in schema and value not in schema["enum"]:
        raise SchemaValidationError(
            f"模型输出字段 {path} 取值 {value!r} 不在允许集合 {list(schema['enum'])!r}"
        )

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise SchemaValidationError(f"模型输出缺少必需字段：{path}.{key}")
        for key, sub_schema in (schema.get("properties") or {}).items():
            if key in value:
                validate_schema(value[key], sub_schema, f"{path}.{key}")

    if isinstance(value, list) and schema.get("items") is not None:
        for index, item in enumerate(value):
            validate_schema(item, schema["items"], f"{path}[{index}]")


class ModelGateway:
    """单一模型网关。产品代码只依赖这一个类，不依赖任何厂商 SDK。"""

    def __init__(
        self,
        *,
        command: str = "merge-semantic",
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
        sleep_fn: Callable[[float], None] | None = None,
        audit_path: str | Path | None = None,
        batch_id: str | None = None,
        session_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.cfg = _load_config(command)
        self.command = command
        self.max_attempts = max(1, int(max_attempts))
        self.backoff_seconds = float(backoff_seconds)
        self.sleep_fn = sleep_fn or time.sleep
        self.audit_path = Path(audit_path) if audit_path else None
        self.batch_id = batch_id
        self._session_factory = session_factory or requests.Session
        self._http_session: Any | None = None

    def _get_session(self) -> Any:
        if self._http_session is None:
            session = self._session_factory()
            # 院自建端点与本地模型多为内网地址，不走环境代理，避免配置漂移。
            if hasattr(session, "trust_env"):
                session.trust_env = False
            self._http_session = session
        return self._http_session

    def close(self) -> None:
        if self._http_session is not None and hasattr(self._http_session, "close"):
            self._http_session.close()
            self._http_session = None

    def _audit_target(
        self, audit_path: str | Path | None, batch_id: str | None
    ) -> Path:
        if audit_path:
            return Path(audit_path)
        if self.audit_path:
            return self.audit_path
        effective_batch = batch_id or self.batch_id
        if effective_batch:
            return model_calls_path(effective_batch)
        return Path("out") / "model_calls.jsonl"

    @staticmethod
    def _extract_content(body: Mapping[str, Any]) -> dict[str, Any]:
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelProtocolError(
                "模型响应缺少 choices[0].message.content", reason="bad_response"
            ) from None
        if isinstance(content, str):
            try:
                data = json.loads(content)
            except (ValueError, TypeError):
                raise ModelProtocolError(
                    "模型响应的 content 不是合法 JSON", reason="bad_json"
                ) from None
        elif isinstance(content, dict):
            data = content
        else:
            raise ModelProtocolError(
                "模型响应的 content 既不是字符串也不是对象", reason="bad_response"
            )
        if not isinstance(data, dict):
            raise ModelProtocolError("模型输出不是 JSON 对象", reason="bad_json")
        return data

    def complete_json(
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: Mapping[str, Any],
        *,
        audit_path: str | Path | None = None,
        batch_id: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """按 OpenAI-compatible ``POST /chat/completions`` 取结构化 JSON。

        成功返回通过 schema 校验的 dict；退避耗尽后抛 :class:`ModelUnreachable`，
        由上层降级（标待人工归并），网关自身不修改任何 group 状态。
        """
        endpoint = self.cfg.base_url + "/chat/completions"
        host = urlparse(self.cfg.base_url).hostname or self.cfg.base_url
        rid = request_id or uuid.uuid4().hex
        prompt_hash = sha256_hex(_canonical_prompt(messages))
        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.cfg.model,
            "messages": list(messages),
            "response_format": {"type": "json_object"},
        }
        audit_target = self._audit_target(audit_path, batch_id)
        session = self._get_session()
        last_reason = "unknown"
        last_error: ModelProtocolError | None = None
        result: dict[str, Any] | None = None

        for attempt in range(1, self.max_attempts + 1):
            started = time.perf_counter()
            usage: Mapping[str, Any] = {}
            verdict = "pending"
            try:
                response = session.post(
                    endpoint,
                    json=payload,
                    headers=headers,
                    timeout=self.cfg.timeout,
                )
                if getattr(response, "status_code", None) != 200:
                    status = getattr(response, "status_code", "none")
                    raise ModelProtocolError(
                        f"模型端点返回 HTTP {status}", reason=f"http_{status}"
                    )
                body = response.json()
                if not isinstance(body, Mapping):
                    raise ModelProtocolError(
                        "模型响应体不是 JSON 对象", reason="bad_response"
                    )
                rid = str(
                    (getattr(response, "headers", {}) or {}).get("X-Request-Id")
                    or body.get("id")
                    or rid
                )
                data = self._extract_content(body)
                validate_schema(data, schema)
                raw_usage = body.get("usage")
                usage = raw_usage if isinstance(raw_usage, Mapping) else {}
                verdict = str(data.get("verdict", "unknown"))
                result = data
            except requests.exceptions.Timeout:
                verdict = "timeout"
                last_reason = "timeout"
            except requests.exceptions.RequestException as exc:
                verdict = "request_failed"
                last_reason = f"request_failed:{type(exc).__name__}"
            except ModelProtocolError as exc:
                verdict = exc.reason or "protocol_error"
                last_reason = verdict
                last_error = exc
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                verdict = "bad_response"
                last_reason = f"bad_response:{type(exc).__name__}"
            finally:
                latency_ms = max(0, int((time.perf_counter() - started) * 1000))
                write_model_call(
                    audit_target,
                    {
                        "model": self.cfg.model,
                        "base_url_host": host,
                        "request_id": rid,
                        "prompt_sha256": prompt_hash,
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                        "latency_ms": latency_ms,
                        "verdict": verdict,
                        "attempt": attempt,
                    },
                )

            if result is not None:
                return result
            if attempt < self.max_attempts:
                self.sleep_fn(self.backoff_seconds * (2 ** (attempt - 1)))

        # 未配置重试时保留具体的协议错误（缺字段 / 类型不符可直接读出来）；
        # 走完退避仍失败才统一按「模型不可达」降级，给人工人话提示。
        if self.max_attempts == 1 and last_error is not None:
            raise last_error
        raise ModelUnreachable(
            f"{UNREACHABLE_MESSAGE}（原因：{last_reason}；已退避重试 "
            f"{self.max_attempts - 1} 次）",
            reason=last_reason,
            attempts=self.max_attempts,
        )


def mark_unreachable(
    group: RootCauseGroup,
    *,
    audit_path: str | Path | None = None,
    note: str = UNREACHABLE_MESSAGE,
) -> RootCauseGroup:
    """模型不可达降级：归因草稿留空并标记，组转「待人工归并」，不开工单。

    延迟 import 避免状态机与网关互相依赖时产生导入环。
    """
    from .merge.state import transition

    group.attribution_draft = ""
    marker = f"{UNREACHABLE_MESSAGE}；归因草稿未生成"
    if marker not in group.rationale:
        group.rationale = (group.rationale + "；" if group.rationale else "") + marker
    if group.state in (GroupState.COLLECTED, GroupState.MERGED_CANDIDATE):
        transition(
            group,
            GroupState.PENDING_MANUAL_MERGE,
            actor="model-gateway",
            note=note,
            audit_path=audit_path,
        )
    return group
