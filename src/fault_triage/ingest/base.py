"""取数适配层公共面：adapter 协议 + 列映射表 + 编码级联 + 字段统一化。

三种取数形态（文件投递 / 只读 SQL 视图 / 正式接口）最终都必须产出
``FlowRecord``（spec.md §2）。本模块只放三路共用的东西：

- :class:`Adapter` 协议：``fetch(window, interface_code) -> FlowRecord 序列``；
- :data:`COLUMN_ALIASES`：三来源常见列名（中文 + 英文别名）→ 内部字段；
- :func:`decode_bytes`：编码级联 utf-8 → utf-8-sig → gb18030 → latin-1；
- :func:`normalize_status` / :func:`normalize_latency` / :func:`normalize_ts`：
  统一化时**保留原值与原单位**（秒 / 毫秒混用）；
- :func:`build_flow_record`：各 adapter 共用的一行构造器；
- :func:`diff_records` / :func:`records_equal`：conformance 逐字段比对；
- :func:`fail_batch`：整批失败写 ``failed-ingest.json``，不产六件套。

纪律：失败不静默改数据；解析不了的行进 quarantine（规则 R6）；凭据不进日志
与产物（错误详情只带错误码与可读原因）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol, Sequence, runtime_checkable

from .. import config
from ..errors import IngestError, error_info
from ..models import FlowRecord, QuarantinedRow, StatusKind, sha256_hex

__all__ = [
    "ENCODING_CASCADE",
    "COLUMN_ALIASES",
    "REQUIRED_FIELDS",
    "OPTIONAL_FIELDS",
    "SEMANTIC_FIELDS",
    "PROVENANCE_FIELDS",
    "MAX_FIELD_CHARS",
    "SIX_PACK_FILES",
    "IngestResult",
    "TimeWindow",
    "Adapter",
    "decode_bytes",
    "normalize_header",
    "detect_header_row",
    "map_columns",
    "missing_optional_columns",
    "semantic_from_mapping",
    "normalize_status",
    "normalize_ts",
    "normalize_latency",
    "normalize_direction",
    "as_text",
    "build_flow_record",
    "diff_records",
    "records_equal",
    "write_failed_ingest_report",
    "fail_batch",
]


# ---------------------------------------------------------------------------
# 常量：编码 / 列映射 / 字段口径
# ---------------------------------------------------------------------------

#: 编码级联回退顺序。latin-1 永不失败，是最后兜底而非「成功解码」。
ENCODING_CASCADE = ("utf-8", "utf-8-sig", "gb18030", "latin-1")

#: Excel 单元格上限；超过即截断并计入 ``IngestResult.truncated``。
MAX_FIELD_CHARS = 32767

#: 各来源列名 → 内部字段。键统一小写、去空格与换行后匹配（见 normalize_header）。
#: 覆盖文件投递（中文表头 / 英文 jsonl 键）、SQL 视图列名与 REST body 键三种来源。
COLUMN_ALIASES: dict[str, str] = {
    # 调用时刻
    "调用时间": "ts",
    "调用时刻": "ts",
    "时间": "ts",
    "timestamp": "ts",
    "call_time": "ts",
    "calltime": "ts",
    "request_time": "ts",
    "ts": "ts",
    # 接口编码
    "接口编码": "interface_code",
    "接口代码": "interface_code",
    "接口编号": "interface_code",
    "interface_code": "interface_code",
    "interfacecode": "interface_code",
    "interface": "interface_code",
    "api_code": "interface_code",
    # 方向
    "方向": "direction",
    "调用方向": "direction",
    "direction": "direction",
    # 状态
    "状态": "status",
    "状态码": "status",
    "status": "status",
    "status_text": "status",
    # 耗时（原值）
    "耗时": "latency",
    "耗时ms": "latency",
    "耗时(ms)": "latency",
    "耗时（毫秒）": "latency",
    "latency": "latency",
    "latency_ms": "latency",
    "raw_latency": "latency",
    "response_time": "latency",
    "responsetime": "latency",
    "duration": "latency",
    "cost": "latency",
    # 耗时单位
    "耗时单位": "latency_unit",
    "时间单位": "latency_unit",
    "latency_unit": "latency_unit",
    "raw_unit": "latency_unit",
    "unit": "latency_unit",
    # 错误码
    "错误码": "error_code",
    "error_code": "error_code",
    "errorcode": "error_code",
    "err_code": "error_code",
    # 错误消息
    "错误信息": "error_message",
    "错误消息": "error_message",
    "error_message": "error_message",
    "errormessage": "error_message",
    "err_msg": "error_message",
    "message": "error_message",
    # 链路 id
    "链路id": "trace_id",
    "链路编号": "trace_id",
    "trace_id": "trace_id",
    "traceid": "trace_id",
    "trace": "trace_id",
    # 原始报文引用
    "原始报文引用": "raw_ref",
    "原文引用": "raw_ref",
    "raw_ref": "raw_ref",
    "rawref": "raw_ref",
    # 来源系统（不进 FlowRecord，仅作溯源元信息）
    "来源系统": "source_system",
    "source_system": "source_system",
    "sourcesystem": "source_system",
}

#: 缺一列就无法构成 FlowRecord 的字段。
REQUIRED_FIELDS = ("ts", "interface_code", "status")

#: 缺列时降级为「部分成功」：其余列照常入站，缺失名记入 ``missing_columns``。
OPTIONAL_FIELDS = (
    "direction",
    "latency",
    "latency_unit",
    "error_code",
    "error_message",
    "trace_id",
    "raw_ref",
    "source_system",
)

#: conformance 比对的业务字段（逐字段相等的对象）。
SEMANTIC_FIELDS = (
    "ts",
    "interface_code",
    "direction",
    "status",
    "status_kind",
    "status_code",
    "latency_ms",
    "raw_status",
    "raw_latency",
    "raw_unit",
    "error_code",
    "error_message",
    "trace_id",
    "raw_ref",
)

#: 来源相关的字段：三形态本就不同（原文、行号、编码、来源标签），单独断言。
PROVENANCE_FIELDS = (
    "raw_sha256",
    "source_line_no",
    "source_byte_offset",
    "source_kind",
    "adapter",
    "raw_text",
)

#: 取证包六件套（任务 42-44 定义），失败批次下这些文件一个都不能出现。
SIX_PACK_FILES = (
    "groups.xlsx",
    "evidence.csv",
    "raw_index.csv",
    "evidence_pack.md",
    "model_calls.jsonl",
    "manifest.json",
)


# ---------------------------------------------------------------------------
# 结果容器与协议
# ---------------------------------------------------------------------------

@dataclass
class IngestResult:
    """一次取数的结果：记录 + 隔离行 + 取数元信息。"""

    records: list[FlowRecord] = field(default_factory=list)
    quarantined: list[QuarantinedRow] = field(default_factory=list)
    encoding: str = ""
    adapter: str = "file_drop_csv"
    source_kind: str = "file_drop_csv"
    header_row_no: int = 0
    total: int = 0
    blank_lines: int = 0
    missing_columns: list[str] = field(default_factory=list)
    #: 超长字段截断次数（xlsx / 视图 CLOB 保护）
    truncated: int = 0
    #: 字段级异常备注，如 ``3:latency_type_drift``（原值保留，不静默改）
    anomalies: list[str] = field(default_factory=list)
    #: http_api 的部分成功标记与错误清单
    partial: bool = False
    errors: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def identity_ok(self) -> bool:
        """计数恒等：total == kept + quarantined（本层无 offloaded）。"""
        return self.total == len(self.records) + len(self.quarantined)


@dataclass(frozen=True)
class TimeWindow:
    """查询时间窗；空的 start/end 表示不过滤。"""

    start: str = ""
    end: str = ""

    def contains(self, ts: str) -> bool:
        value = normalize_ts(as_text(ts))
        if self.start and value < self.start:
            return False
        if self.end and value > self.end:
            return False
        return True


@runtime_checkable
class Adapter(Protocol):
    """三路 adapter 共同遵守的协议。"""

    def fetch(self, window: TimeWindow, interface_code: str = "") -> Sequence[FlowRecord]:
        ...


# ---------------------------------------------------------------------------
# 编码 / 表头 / 列映射
# ---------------------------------------------------------------------------

def decode_bytes(data: bytes) -> tuple[str, str]:
    """编码级联回退并返回 ``(解码文本, 实际采用的编码)``。

    latin-1 兜底永不抛错，保证「不因编码问题丢行」；真正解不出语义的行由
    JSON 解析 / 列校验判为脏行进 quarantine，而不是在这里静默丢弃。
    """
    # UTF-8 解码器会把 BOM 当普通 U+FEFF 收下，必须在级联前先识别，
    # 否则「实际采用的编码」会被误记为 utf-8 且首行多出一个不可见字符。
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for enc in ENCODING_CASCADE:
        try:
            return data.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1", errors="replace"), "latin-1"


def normalize_header(name: str) -> str:
    """列名归一：去所有空白（含换行）后转小写。"""
    return re.sub(r"\s+", "", name or "").lower()


def detect_header_row(rows: list[list[str]]) -> int:
    """探测表头行：首个「非空单元格 ≥ 3」的行（跳过说明性表头）。"""
    for idx, row in enumerate(rows):
        if sum(1 for cell in row if (cell or "").strip()) >= 3:
            return idx
    return 0


def map_columns(header: list[str]) -> tuple[dict[str, int], list[str]]:
    """列名 → 内部字段的下标映射；同时回报 **必需** 缺列清单。"""
    mapping: dict[str, int] = {}
    for idx, raw_name in enumerate(header):
        key = COLUMN_ALIASES.get(normalize_header(raw_name))
        if key and key not in mapping:
            mapping[key] = idx
    missing = [f for f in REQUIRED_FIELDS if f not in mapping]
    return mapping, missing


def missing_optional_columns(mapping: dict[str, int]) -> list[str]:
    """可选缺列清单：这些列缺失时降级为部分成功，不挡住其余列入站。"""
    return [f for f in OPTIONAL_FIELDS if f not in mapping]


# ---------------------------------------------------------------------------
# 字段统一化：保留原值与原单位
# ---------------------------------------------------------------------------

def as_text(value: Any) -> str:
    """任意来源的字段值 → 文本；None → 空串，结构化值 → 紧凑 JSON。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(value)


def normalize_status(raw: str) -> tuple[str, StatusKind, int]:
    """状态原值 → ``(原值, 归一语义, 数字码)``；原值原样保留。"""
    value = (raw or "").strip()
    upper = value.upper()
    code = int(value) if value.isdigit() else -1
    if upper in ("TIMEOUT", "TIMED_OUT", "超时"):
        return value, StatusKind.TIMEOUT, code
    if upper in ("ERROR", "FAIL", "FAILED", "失败"):
        return value, StatusKind.ERROR, code
    if upper in ("OK", "SUCCESS", "成功"):
        return value, StatusKind.OK, code
    if code >= 400:
        return value, StatusKind.ERROR, code
    if code >= 200:
        return value, StatusKind.OK, code
    # 取不出语义的原值一律按 error 处理：宁可保底留存，不可静默放过。
    return value, StatusKind.ERROR, code


def normalize_ts(raw: str) -> str:
    """调用时刻归一为 UTC ISO8601；解析不了就原样保留（不静默改数据）。"""
    value = (raw or "").strip()
    if not value:
        return value
    text = value.replace("/", "-")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_latency(raw: str, unit: str) -> tuple[Optional[int], str, str]:
    """耗时归一为毫秒，同时保留原值与原单位（秒 / 毫秒混用）。"""
    value = (raw or "").strip()
    unit_norm = (unit or "").strip().lower()
    if not value:
        return None, value, unit_norm
    try:
        num = float(value)
    except ValueError:
        return None, value, unit_norm
    if unit_norm in ("s", "sec", "secs", "second", "seconds", "秒"):
        return int(round(num * 1000)), value, unit_norm
    if unit_norm in ("ms", "milli", "millis", "毫秒"):
        return int(round(num)), value, unit_norm
    # 无单位列时按量级判断：带小数点按秒，其余按毫秒。
    if "." in value:
        return int(round(num * 1000)), value, unit_norm or "s"
    return int(round(num)), value, unit_norm or "ms"


def normalize_direction(raw: str) -> str:
    value = (raw or "").strip().upper()
    if value in ("IN", "INBOUND", "入站", "入", "接收"):
        return "INBOUND"
    if value in ("OUT", "OUTBOUND", "出站", "出", "发送"):
        return "OUTBOUND"
    return value


# ---------------------------------------------------------------------------
# 统一的一行构造器
# ---------------------------------------------------------------------------

def semantic_from_mapping(
    values: dict[str, Any],
    mapping: dict[str, int],
    *,
    truncate: bool = False,
) -> tuple[dict[str, Any], int]:
    """按列映射表从一行取值，产出内部字段字典；返回 ``(semantic, 截断次数)``。

    ``values`` 可以是列表（csv / xlsx / 视图行）或字典（jsonl / REST body）。
    """
    semantic: dict[str, Any] = {}
    truncated = 0
    if isinstance(values, dict):
        for name, value in values.items():
            key = COLUMN_ALIASES.get(normalize_header(as_text(name)))
            if key and key not in semantic:
                text = as_text(value)
                if truncate and len(text) > MAX_FIELD_CHARS:
                    text = text[:MAX_FIELD_CHARS]
                    truncated += 1
                semantic[key] = text
    else:
        for key, idx in mapping.items():
            value = values[idx] if idx < len(values) else ""
            text = as_text(value)
            if truncate and len(text) > MAX_FIELD_CHARS:
                text = text[:MAX_FIELD_CHARS]
                truncated += 1
            semantic[key] = text
    # 兼容 jsonl 直接给 raw_latency / raw_unit 而不给 latency / latency_unit
    if "latency" not in semantic and "raw_latency" in values:
        semantic["latency"] = as_text(values["raw_latency"])
    if "latency_unit" not in semantic and "raw_unit" in values:
        semantic["latency_unit"] = as_text(values["raw_unit"])
    if "ts" not in semantic and "call_time" in values:
        semantic["ts"] = as_text(values["call_time"])
    return semantic, truncated


def _pick(semantic: dict[str, Any], *names: str) -> str:
    for name in names:
        if name in semantic:
            return as_text(semantic[name])
    return ""


def build_flow_record(
    semantic: dict[str, Any],
    *,
    source_line_no: int,
    source_kind: str,
    adapter: str,
    source_byte_offset: int = 0,
    raw_text: str | None = None,
) -> FlowRecord:
    """由内部字段字典构造 ``FlowRecord``；必填字段缺失时抛 ``ValueError``。

    调用方负责把 ``ValueError`` 转成 quarantine 行，保证「解析失败不静默丢」。
    """
    ts_raw = _pick(semantic, "ts", "call_time", "timestamp")
    interface_code = _pick(semantic, "interface_code").strip()
    status_raw = _pick(semantic, "status")
    if not ts_raw.strip():
        raise ValueError("ts 为空")
    if not interface_code:
        raise ValueError("interface_code 为空")

    status, status_kind, status_code = normalize_status(status_raw)
    raw_latency = _pick(semantic, "latency", "raw_latency")
    raw_unit = _pick(semantic, "latency_unit", "raw_unit")
    latency_ms, raw_latency, raw_unit = normalize_latency(raw_latency, raw_unit)

    text = raw_text if raw_text is not None else json.dumps(
        {k: as_text(v) for k, v in semantic.items()},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return FlowRecord(
        ts=normalize_ts(ts_raw),
        interface_code=interface_code,
        direction=normalize_direction(_pick(semantic, "direction")),
        status=status,
        status_kind=status_kind,
        status_code=status_code,
        latency_ms=latency_ms,
        raw_status=status_raw,
        raw_latency=raw_latency,
        raw_unit=raw_unit,
        error_code=_pick(semantic, "error_code"),
        error_message=_pick(semantic, "error_message"),
        trace_id=_pick(semantic, "trace_id"),
        raw_ref=_pick(semantic, "raw_ref"),
        raw_sha256=sha256_hex(text.encode("utf-8")),
        source_line_no=source_line_no,
        source_byte_offset=source_byte_offset,
        source_kind=source_kind,
        adapter=adapter,
        raw_text=text,
    )


# ---------------------------------------------------------------------------
# conformance：逐字段差异报告
# ---------------------------------------------------------------------------

def diff_records(
    expected: Sequence[FlowRecord],
    actual: Sequence[FlowRecord],
    *,
    fields: Sequence[str] = SEMANTIC_FIELDS,
) -> list[str]:
    """逐字段比对两条记录序列，返回可读差异清单（空列表表示完全一致）。"""
    diffs: list[str] = []
    if len(expected) != len(actual):
        diffs.append(f"记录条数：期望 {len(expected)}，实际 {len(actual)}")
    for idx in range(min(len(expected), len(actual))):
        left, right = expected[idx], actual[idx]
        for name in fields:
            a, b = getattr(left, name), getattr(right, name)
            if a != b:
                diffs.append(f"第 {idx + 1} 行.{name}：期望 {a!r}，实际 {b!r}")
    return diffs


def records_equal(
    expected: Sequence[FlowRecord],
    actual: Sequence[FlowRecord],
    *,
    fields: Sequence[str] = SEMANTIC_FIELDS,
) -> bool:
    return not diff_records(expected, actual, fields=fields)


# ---------------------------------------------------------------------------
# 整批失败：失败报告 + 不产半成品
# ---------------------------------------------------------------------------

def write_failed_ingest_report(
    out_dir: str | Path,
    batch_id: str,
    error: IngestError,
    *,
    source_kind: str = "",
    detail: str = "",
) -> Path:
    """写 ``out/<批次>/failed-ingest.json``；只写失败报告，不产六件套。"""
    spec = error_info(error.code)
    batch_dir = Path(out_dir) / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "batch_id": batch_id,
        "result": "failed",
        "stage": "ingest",
        "source_kind": source_kind,
        "code": error.code,
        "reason": spec.zh,
        "detail": config.redact(detail or error.detail),
        "batch_fatal": spec.batch_fatal,
        "suggestion": spec.suggestion,
        "investigation_order": [
            s.strip() for s in re.split(r"[①②③④⑤⑥]", spec.suggestion) if s.strip()
        ],
        "artifacts": [],
        "note": "取数整批失败：未产出取证包六件套，未静默改数据。",
    }
    path = batch_dir / "failed-ingest.json"
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def fail_batch(
    out_dir: str | Path,
    batch_id: str,
    error: IngestError,
    *,
    source_kind: str = "",
    detail: str = "",
) -> tuple[Path, int]:
    """整批失败收口：写失败报告并返回 ``(报告路径, 进程退出码)``。

    整批失败（``batch_fatal``）返回退出码 1；部分成功返回 0，由调用方继续
    处理已入站记录。CLI 集成由任务 46 完成，本函数只提供可测的纯逻辑。
    """
    path = write_failed_ingest_report(
        out_dir, batch_id, error, source_kind=source_kind, detail=detail
    )
    return path, 1 if error_info(error.code).batch_fatal else 0
