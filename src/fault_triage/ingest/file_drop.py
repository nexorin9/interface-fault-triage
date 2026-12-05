"""取数形态 ①：文件投递（ESB / 网关每日导出）。

三路分支：``.csv``（多表头 / GB18030 / BOM / 截断行）、``.jsonl``（逐行解析，
末行截断进 quarantine）、``.xlsx``（说明表头 / 合并单元格 / 超长字段截断）。

现场脏数据一律「解析不了就隔离，绝不丢弃」（规则 R6）。共用的编码级联、
列映射与字段归一在 :mod:`fault_triage.ingest.base`，本模块只保留文件形态
特有的物理行定位与脏行判定。

**兼容契约**：``read_csv_flow_records`` / ``decode_bytes`` / ``detect_header_row``
/ ``ENCODING_CASCADE`` / ``IngestResult`` 保持原有导入路径与行为。
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Iterator

from ..errors import IngestError
from ..models import FlowRecord, QuarantinedRow, sha256_hex
from .base import (
    COLUMN_ALIASES,
    ENCODING_CASCADE,
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    IngestResult,
    TimeWindow,
    Adapter,
    as_text,
    build_flow_record,
    decode_bytes,
    detect_header_row,
    map_columns,
    missing_optional_columns,
    normalize_direction as _norm_direction,
    normalize_header as _norm_header,
    normalize_latency as _norm_latency,
    normalize_status as _norm_status,
    normalize_ts as _norm_ts,
    semantic_from_mapping,
)

__all__ = [
    "ENCODING_CASCADE",
    "COLUMN_ALIASES",
    "REQUIRED_FIELDS",
    "IngestResult",
    "decode_bytes",
    "detect_header_row",
    "read_csv_flow_records",
    "read_jsonl_flow_records",
    "read_xlsx_flow_records",
    "FileDropAdapter",
]


def _map_columns(header: list[str]) -> tuple[dict[str, int], list[str]]:
    """列名 → 内部字段的下标映射；同时回报缺列清单（向后兼容的模块内别名）。"""
    return map_columns(header)


def _cell(row: list[str], mapping: dict[str, int], key: str) -> str:
    idx = mapping.get(key)
    if idx is None or idx >= len(row):
        return ""
    return (row[idx] or "").strip()


def _iter_physical_records(text: str) -> Iterator[tuple[list[str], int, int]]:
    """按物理行还原 csv 记录，逐条给出 ``(字段, 起始行号, 结束行号)``。"""
    reader = csv.reader(io.StringIO(text))
    prev_line = 0
    for fields in reader:
        end = reader.line_num
        start = prev_line + 1
        prev_line = end
        yield fields, start, end


# ---------------------------------------------------------------------------
# 分支 1：csv（保持原有行为）
# ---------------------------------------------------------------------------

def read_csv_flow_records(path: str | Path) -> IngestResult:
    """读 ESB csv 导出，产出 ``FlowRecord`` 序列与隔离行。"""
    p = Path(path)
    data = p.read_bytes()
    _, encoding = decode_bytes(data)

    # 原始字节按 \n 切行：UTF-8 / GB18030 的多字节序列都不会含 0x0A，切分安全。
    raw_byte_lines = data.split(b"\n")
    decoded_lines = [
        (bl[:-1] if bl.endswith(b"\r") else bl).decode(encoding, errors="replace")
        for bl in raw_byte_lines
    ]
    parse_text = "\n".join(decoded_lines)

    result = IngestResult(encoding=encoding)

    records = list(_iter_physical_records(parse_text))
    if not records:
        return result

    header_idx = detect_header_row([fields for fields, _, _ in records])
    header_fields = records[header_idx][0]
    result.header_row_no = records[header_idx][1]
    mapping, missing = _map_columns(header_fields)
    # 必需缺列 → 整行隔离；可选缺列 → 部分成功，其余列照常入站。
    result.missing_columns = missing + missing_optional_columns(mapping)

    for fields, start, end in records[header_idx + 1 :]:
        if not fields or all((c or "").strip() == "" for c in fields):
            result.blank_lines += 1
            continue
        result.total += 1
        raw_text = "".join(decoded_lines[start - 1 : end])
        if missing:
            result.quarantined.append(
                QuarantinedRow(
                    source_line_no=start,
                    reason="missing_columns: " + ",".join(missing),
                    raw_line=raw_text,
                )
            )
            continue
        if len(fields) < len(header_fields):
            result.quarantined.append(
                QuarantinedRow(source_line_no=start, reason="truncated_row", raw_line=raw_text)
            )
            continue
        if len(fields) > len(header_fields) and any(
            (c or "").strip() for c in fields[len(header_fields) :]
        ):
            result.quarantined.append(
                QuarantinedRow(
                    source_line_no=start, reason="field_count_mismatch", raw_line=raw_text
                )
            )
            continue
        try:
            result.records.append(
                _build_record(fields, mapping, start, end, decoded_lines, raw_byte_lines, result)
            )
        except ValueError as exc:
            result.quarantined.append(
                QuarantinedRow(
                    source_line_no=start, reason=f"field_value_invalid: {exc}", raw_line=raw_text
                )
            )
    return result


def _build_record(
    fields: list[str],
    mapping: dict[str, int],
    start_line: int,
    end_line: int,
    decoded_lines: list[str],
    raw_byte_lines: list[bytes],
    result: IngestResult,
) -> FlowRecord:
    raw_text = "".join(decoded_lines[start_line - 1 : end_line])
    payload = raw_text.encode("utf-8")
    raw_sha = sha256_hex(payload)

    status_raw = _cell(fields, mapping, "status")
    status, status_kind, status_code = _norm_status(status_raw)
    latency_ms, raw_latency, raw_unit = _norm_latency(
        _cell(fields, mapping, "latency"), _cell(fields, mapping, "latency_unit")
    )
    ts = _norm_ts(_cell(fields, mapping, "ts"))
    if not ts:
        raise ValueError("ts 为空")
    interface_code = _cell(fields, mapping, "interface_code")
    if not interface_code:
        raise ValueError("interface_code 为空")

    byte_offset = sum(len(bl) + 1 for bl in raw_byte_lines[: start_line - 1])

    return FlowRecord(
        ts=ts,
        interface_code=interface_code,
        direction=_norm_direction(_cell(fields, mapping, "direction")),
        status=status,
        status_kind=status_kind,
        status_code=status_code,
        latency_ms=latency_ms,
        raw_status=status_raw,
        raw_latency=raw_latency,
        raw_unit=raw_unit,
        error_code=_cell(fields, mapping, "error_code"),
        error_message=_cell(fields, mapping, "error_message"),
        trace_id=_cell(fields, mapping, "trace_id"),
        raw_ref=_cell(fields, mapping, "raw_ref"),
        raw_sha256=raw_sha,
        source_line_no=start_line,
        source_byte_offset=byte_offset,
        source_kind=result.source_kind,
        adapter=result.adapter,
        raw_text=raw_text,
    )


# ---------------------------------------------------------------------------
# 分支 2：jsonl（逐行解析，末行截断进 quarantine）
# ---------------------------------------------------------------------------

def read_jsonl_flow_records(
    path: str | Path,
    *,
    source_kind: str = "file_drop_jsonl",
    adapter: str = "file_drop_jsonl",
) -> IngestResult:
    """读 ESB 每日导出的 jsonl；逐物理行解析，坏行不崩溃、不丢弃。"""
    data = Path(path).read_bytes()
    text, encoding = decode_bytes(data)
    if text.startswith("\ufeff"):
        text = text[1:]

    raw_byte_lines = data.split(b"\n")
    result = IngestResult(encoding=encoding, source_kind=source_kind, adapter=adapter)
    last_content_line = max(
        (i for i, bl in enumerate(raw_byte_lines, start=1) if bl.strip()), default=0
    )

    for line_no, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if not line.strip():
            result.blank_lines += 1
            continue
        result.total += 1
        raw_line_for_quarantine = line
        byte_offset = sum(len(bl) + 1 for bl in raw_byte_lines[: line_no - 1])

        try:
            payload = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            reason = "truncated_json" if line_no == last_content_line else "invalid_json"
            result.quarantined.append(
                QuarantinedRow(line_no, reason, raw_line_for_quarantine)
            )
            continue
        if not isinstance(payload, dict):
            result.quarantined.append(
                QuarantinedRow(line_no, "not_object", raw_line_for_quarantine)
            )
            continue
        if payload.get("row_kind") == "header":
            # 说明性表头不是流水行，不计入 total
            result.total -= 1
            continue

        semantic, _ = semantic_from_mapping(payload, {})
        # 类型漂移：latency 为字符串/数值都接受；转换失败留原值并标异常。
        raw_latency_value = payload.get("latency", payload.get("raw_latency", ""))
        if raw_latency_value is not None and not isinstance(
            raw_latency_value, (str, int, float)
        ):
            result.anomalies.append(f"{line_no}:latency_type_drift")
            semantic["latency"] = as_text(raw_latency_value)
        if payload.get("trace_id") in (None, ""):
            semantic["trace_id"] = ""

        try:
            result.records.append(
                build_flow_record(
                    semantic,
                    source_line_no=line_no,
                    source_byte_offset=byte_offset,
                    source_kind=source_kind,
                    adapter=adapter,
                    raw_text=line,
                )
            )
        except ValueError as exc:
            result.quarantined.append(
                QuarantinedRow(line_no, f"field_value_invalid: {exc}", raw_line_for_quarantine)
            )
    return result


# ---------------------------------------------------------------------------
# 分支 3：xlsx（多表头 / 合并单元格 / 超长字段）
# ---------------------------------------------------------------------------

def _expand_merged_cells(rows: list[list[str]], merged_ranges: list[str]) -> None:
    """把合并单元格展开为左上角值（现场：表头区合并后只有首格有值）。"""
    for rng in merged_ranges:
        m = re.match(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", str(rng))
        if not m:
            continue
        start_col, start_row, end_col, end_row = m.groups()
        col_to_idx = lambda letters: sum(
            (ord(ch) - 64) * (26 ** (len(letters) - i - 1)) for i, ch in enumerate(letters)
        ) - 1
        c1, r1, c2, r2 = col_to_idx(start_col), int(start_row) - 1, col_to_idx(end_col), int(end_row) - 1
        if r1 >= len(rows) or c1 >= len(rows[r1]):
            continue
        top_value = rows[r1][c1]
        for r in range(r1, min(r2, len(rows) - 1) + 1):
            for c in range(c1, min(c2, len(rows[r]) - 1) + 1):
                rows[r][c] = top_value


def read_xlsx_flow_records(
    path: str | Path,
    *,
    source_kind: str = "file_drop_xlsx",
    adapter: str = "file_drop_xlsx",
) -> IngestResult:
    """读 ESB xlsx 导出：自动探测表头行、展开合并单元格、超长字段截断。"""
    from openpyxl import load_workbook

    wb = load_workbook(Path(path), data_only=True)
    ws = wb.active
    rows: list[list[str]] = [
        [as_text(cell.value) for cell in row]
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=ws.max_column)
    ]
    _expand_merged_cells(rows, [str(rng) for rng in ws.merged_cells.ranges])

    result = IngestResult(encoding="xlsx", source_kind=source_kind, adapter=adapter)
    if not rows:
        return result

    header_idx = detect_header_row(rows)
    header = rows[header_idx]
    result.header_row_no = header_idx + 1
    mapping, missing = map_columns(header)
    result.missing_columns = missing + missing_optional_columns(mapping)

    for offset, fields in enumerate(rows[header_idx + 1 :]):
        line_no = header_idx + 2 + offset
        if not fields or all((c or "").strip() == "" for c in fields):
            result.blank_lines += 1
            continue
        result.total += 1
        raw_text = ",".join(fields)
        if missing:
            result.quarantined.append(
                QuarantinedRow(line_no, "missing_columns: " + ",".join(missing), raw_text)
            )
            continue
        if len(fields) < len(header):
            result.quarantined.append(
                QuarantinedRow(line_no, "truncated_row", raw_text)
            )
            continue
        semantic, truncated = semantic_from_mapping(fields, mapping, truncate=True)
        result.truncated += truncated
        try:
            result.records.append(
                build_flow_record(
                    semantic,
                    source_line_no=line_no,
                    source_byte_offset=0,
                    source_kind=source_kind,
                    adapter=adapter,
                    raw_text=raw_text,
                )
            )
        except ValueError as exc:
            result.quarantined.append(
                QuarantinedRow(line_no, f"field_value_invalid: {exc}", raw_text)
            )
    return result


# ---------------------------------------------------------------------------
# adapter 包装：统一 fetch(window, interface_code) 协议
# ---------------------------------------------------------------------------

class FileDropAdapter:
    """把文件投递三分支包成 :class:`~fault_triage.ingest.base.Adapter`。"""

    def __init__(
        self,
        path: str | Path,
        *,
        file_format: str = "",
        source_kind: str = "",
        adapter: str = "",
    ) -> None:
        self.path = Path(path)
        suffix = (file_format or self.path.suffix.lstrip(".")).lower()
        readers = {
            "jsonl": read_jsonl_flow_records,
            "csv": read_csv_flow_records,
            "xlsx": read_xlsx_flow_records,
            "xlsm": read_xlsx_flow_records,
        }
        if suffix not in readers:
            raise IngestError("ingest.unreadable", f"不支持的文件形态：{suffix}")
        self.reader = readers[suffix]
        self.default_source_kind = "file_drop_" + ("jsonl" if suffix == "jsonl" else suffix)
        self.source_kind = source_kind or self.default_source_kind
        self.adapter = adapter or self.source_kind

    def read(self) -> IngestResult:
        if self.reader is read_csv_flow_records:
            result = self.reader(self.path)
            result.source_kind = self.source_kind
            result.adapter = self.adapter
            return result
        return self.reader(
            self.path, source_kind=self.source_kind, adapter=self.adapter
        )

    def fetch(self, window: TimeWindow, interface_code: str = "") -> list[FlowRecord]:
        result = self.read()
        return [
            rec
            for rec in result.records
            if window.contains(rec.ts)
            and (not interface_code or rec.interface_code == interface_code)
        ]
