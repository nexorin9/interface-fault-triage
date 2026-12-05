"""内容路由：五类报文分流 + 路由决定可回查。

源产物 ``headroom/transforms/pipeline.py:197`` 的 ``ContentRouter`` 检测内容类型
并选对应压缩器；本轮把「上下文内容类型」换成「接口流水报文类型」：
log / json / prose / diff / field 各进各自的冗余估算器。
判定优先级：**json → field → diff → log → prose**（JSON 优先，残差再判）。
每次路由留下可回查决定：走了哪个估算器、依据什么特征、reason 非空。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .estimators import get_estimator
from .models import sha256_hex

__all__ = [
    "DOMAIN_TYPES",
    "ROUTE_PRIORITY",
    "RouteDecision",
    "extract_features",
    "classify",
    "route",
    "route_text",
]

#: 五类报文类型；元组顺序即优先级。
DOMAIN_TYPES = ("json", "field", "diff", "log", "prose")
ROUTE_PRIORITY = DOMAIN_TYPES

_KV_RE = re.compile(
    r'(?:^|[\s,;])([A-Za-z_][\w.\-]*)\s*[:=]\s*(?:"[^"]*"|\'[^\']*\'|[^\s,;]+)'
)
_LOG_PREFIX_RE = re.compile(
    r"(?m)^\s*(?:\[(?:INFO|WARN|WARNING|ERROR|DEBUG|FATAL)\]"
    r"|(?:INFO|WARN|WARNING|ERROR|DEBUG|FATAL)\b"
    r"|\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})"
)
_HUNK_RE = re.compile(r"(?m)^\s*@@")


@dataclass(frozen=True)
class RouteDecision:
    """一次路由决定（可回查）：记录 → 类型 → 特征 → 估算器 → 理由。"""

    record_id: str
    source_line_no: int
    detected_type: str
    features: dict[str, Any] = field(default_factory=dict)
    chosen_estimator: str = ""
    reason: str = ""
    raw_sha256: str = ""
    threshold: float = 0.0

    def as_row(self) -> dict[str, Any]:
        """给路由决定表导出用的扁平行。"""
        return {
            "record_id": self.record_id,
            "source_line_no": self.source_line_no,
            "detected_type": self.detected_type,
            "chosen_estimator": self.chosen_estimator,
            "reason": self.reason,
            "raw_sha256": self.raw_sha256,
            "threshold": self.threshold,
        }


def extract_features(text: str) -> dict[str, Any]:
    """从 error_message / 报文片段提取可判别特征。"""
    value = text or ""
    stripped = value.strip()
    features: dict[str, Any] = {
        "line_count": len(value.splitlines()),
        "char_count": len(value),
        "json_ok": False,
        "json_top_kind": "",
        "json_error": "",
        "kv_keys": [],
        "kv_count": 0,
        "has_hunk_header": bool(_HUNK_RE.search(value)),
        "has_file_headers": ("---" in value and "+++" in value),
        "diff_lines": 0,
        "log_prefix_lines": 0,
        "has_replacement_char": "\ufffd" in value,
        "leading_brace": stripped.startswith(("{", "[")),
    }
    features["diff_lines"] = sum(
        1
        for line in value.splitlines()
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )
    features["log_prefix_lines"] = len(_LOG_PREFIX_RE.findall(value))

    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
        except (ValueError, TypeError, RecursionError) as exc:
            features["json_error"] = str(exc)[:200]
        else:
            if isinstance(parsed, dict):
                features["json_ok"] = True
                features["json_top_kind"] = "dict"
            elif isinstance(parsed, list):
                features["json_ok"] = True
                features["json_top_kind"] = "list"

    keys = sorted(set(_KV_RE.findall(value)))
    features["kv_keys"] = keys
    features["kv_count"] = len(keys)
    return features


def classify(
    text: str, features: Mapping[str, Any] | None = None
) -> tuple[str, dict[str, Any], str]:
    """按优先级判定报文类型，返回 ``(类型, 特征, 非空理由)``。"""
    f = dict(features) if features is not None else extract_features(text)

    if f.get("json_ok"):
        return (
            "json",
            f,
            f"json.loads 成功且顶层为 {f.get('json_top_kind')}，按 JSON 结构重复度估算",
        )
    if f.get("kv_count", 0) >= 3:
        keys = ", ".join(f.get("kv_keys", [])[:6])
        return "field", f, f"识别到 {f['kv_count']} 个字段键（{keys}），按字段取值基数估算"
    if f.get("has_hunk_header") or f.get("has_file_headers") or f.get("diff_lines", 0) >= 2:
        return (
            "diff",
            f,
            f"识别到 @@ hunk/文件头或 {f.get('diff_lines')} 条 +/- 行，按 hunk 相似度估算",
        )
    if f.get("log_prefix_lines", 0) >= 1:
        return (
            "log",
            f,
            f"识别到 {f['log_prefix_lines']} 行日志前缀（时间戳/级别），按行模板重复度估算",
        )
    return "prose", f, "自由文本：未命中前四类特征，按措辞重复度估算"


def _identity(item: Any, text: str) -> tuple[str, int, str]:
    if isinstance(item, Mapping):
        record_id = str(item.get("record_id") or f"row:{item.get('source_line_no', 0)}")
        line_no = int(item.get("source_line_no", 0))
        digest = str(item.get("raw_sha256") or sha256_hex(text.encode("utf-8")))
        return record_id, line_no, digest
    record_id = getattr(item, "cache_key", "") or "sha256:" + sha256_hex(text.encode("utf-8"))
    line_no = int(getattr(item, "source_line_no", 0))
    digest = getattr(item, "raw_sha256", "") or sha256_hex(text.encode("utf-8"))
    return str(record_id), line_no, str(digest)


def route(
    record: Any,
    text: str | None = None,
    *,
    forced_type: str | None = None,
    prose_threshold: float = 0.0,
) -> RouteDecision:
    """对一条记录路由；``forced_type`` 供注册表自扩展与测试显式指定。"""
    if text is None:
        text = (
            getattr(record, "error_message", "")
            or getattr(record, "raw_text", "")
            or str(record)
        )
    record_id, line_no, digest = _identity(record, text)
    detected, features, reason = classify(text)

    if forced_type is not None:
        detected = forced_type
        reason = f"{reason}；显式指定类型 {forced_type!r}"

    # 按注册表查找：未注册即显式报错，不静默走默认分支
    get_estimator(detected)
    return RouteDecision(
        record_id=record_id,
        source_line_no=line_no,
        detected_type=detected,
        features=features,
        chosen_estimator=detected,
        reason=reason,
        raw_sha256=digest,
        threshold=prose_threshold,
    )


def route_text(
    text: str,
    *,
    source_line_no: int = 0,
    record_id: str | None = None,
    forced_type: str | None = None,
) -> RouteDecision:
    """纯文本路由快捷入口（无需构造 FlowRecord）。"""
    payload = {"source_line_no": source_line_no, "record_id": record_id}
    return route(payload, text=text, forced_type=forced_type)
