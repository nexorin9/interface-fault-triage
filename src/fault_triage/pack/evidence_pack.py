"""取证包六件套导出：根因组表 xlsx + 证据行 csv + 原文索引 + 取证包 md +
model_calls.jsonl（第六件为批次 manifest，由 ledger 写入）。

所有表格样式值来自 ``pack/theme.py`` → ``tokens.json``，本模块不出现裸色值。
出包编排走「暂存目录 → 残留自检 → 原子落位」，自检不过不留半成品。
"""

from __future__ import annotations

import csv
import json
import shutil
import uuid
from collections import defaultdict
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from ..desensitize import assert_clean_export_dir
from ..ledger import write_batch_state, write_manifest
from ..models import FlowRecord, RootCauseGroup
from ..theme import get_theme
from .theme import apply_skeleton, column_widths

__all__ = [
    "GROUP_HEADERS",
    "EVIDENCE_HEADERS",
    "RAW_INDEX_HEADERS",
    "MAX_ROWS_PER_SHEET",
    "export_groups_xlsx",
    "export_evidence_csv",
    "export_raw_index",
    "export_pack_md",
    "export_model_calls",
    "export_evidence_pack",
]

#: 根因组表列头：显示名与内部键一一对应。内部键决定样式角色（走 theme 映射）。
GROUP_HEADERS = (
    "组号", "接口编码", "状态", "首条错误消息", "证据行范围",
    "保留行数", "原文键数", "归因草稿", "幂等键",
)
_GROUP_KEYS = (
    "group_id", "interface_code", "state", "first_error_message",
    "evidence_line_range", "retained_count", "raw_key_count",
    "attribution_draft", "idempotency_key",
)

EVIDENCE_HEADERS = (
    "组号", "trace_id", "source_line_no", "interface_code", "status原值",
    "error_code", "error_message摘要", "raw_sha256", "cache_key",
)

RAW_INDEX_HEADERS = (
    "组号", "接口编码", "trace_id", "cache_key", "raw_sha256", "取回命令",
)

MAX_ROWS_PER_SHEET = 200
_SUMMARY_CHARS = 120


def _state_of(group: RootCauseGroup) -> str:
    state = group.state
    return state.value if isinstance(state, Enum) else str(state)


def _record_lookup(records: Optional[Sequence[FlowRecord]]) -> dict[Any, FlowRecord]:
    lookup: dict[Any, FlowRecord] = {}
    for rec in records or ():
        lookup[(rec.trace_id, rec.source_line_no)] = rec
        lookup[rec.cache_key] = rec
    return lookup


def _first_message(group: RootCauseGroup, lookup: Mapping[Any, FlowRecord]) -> str:
    for ref in group.evidence_refs:
        rec = lookup.get((ref.trace_id, ref.log_line)) or lookup.get(ref.cache_key)
        if rec is not None and rec.error_message:
            return _summarize(rec.error_message)
    return _summarize(group.rationale or group.error_code)


def _summarize(text: str) -> str:
    value = str(text or "").replace("\n", " ").strip()
    return value if len(value) <= _SUMMARY_CHARS else value[:_SUMMARY_CHARS] + "…"


def _group_rows(
    groups: Sequence[RootCauseGroup],
    lookup: Mapping[Any, FlowRecord],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for group in groups:
        lines = [int(ref.log_line) for ref in group.evidence_refs]
        rows.append({
            "group_id": str(group.group_id),
            "interface_code": str(group.interface_code),
            "state": _state_of(group),
            "first_error_message": _first_message(group, lookup),
            "evidence_line_range": f"{min(lines)}-{max(lines)}" if lines else "",
            "retained_count": len(group.evidence_refs),
            "raw_key_count": len({ref.cache_key for ref in group.evidence_refs}),
            "attribution_draft": _summarize(group.attribution_draft or group.rationale),
            "idempotency_key": str(group.idempotency_key or ""),
        })
    return rows


def _safe_sheet_name(name: str, used: set[str]) -> str:
    """Excel sheet 名 ≤31 字符且不含非法字符；重名加后缀。"""
    base = "".join(c for c in str(name) if c not in "[]:*?/\\").strip() or "sheet"
    base = base[:31]
    candidate, idx = base, 2
    while candidate in used:
        suffix = f"-{idx}"
        candidate = base[: 31 - len(suffix)] + suffix
        idx += 1
    used.add(candidate)
    return candidate


# --------------------------------------------------------------------------
# 1) 根因组表 xlsx
# --------------------------------------------------------------------------
def _write_group_sheet(
    wb: Workbook,
    sheet_name: str,
    groups: Sequence[RootCauseGroup],
    lookup: Mapping[Any, FlowRecord],
) -> None:
    ws = wb.create_sheet(sheet_name)
    internal_rows = _group_rows(groups, lookup)
    # 骨架样式（冻结首行 / 列宽 / 等宽 / 数字右对齐 / 状态色块）全部走 theme。
    apply_skeleton(ws, _GROUP_KEYS, internal_rows, state_column="state")

    # 内部键只用于样式角色；显示给厂商的是中文列头，保留表头样式。
    for col_index, label in enumerate(GROUP_HEADERS, start=1):
        ws.cell(row=1, column=col_index, value=label)
    display_rows = [
        {cn: row.get(key, "") for cn, key in zip(GROUP_HEADERS, _GROUP_KEYS)}
        for row in internal_rows
    ]
    widths = column_widths(list(GROUP_HEADERS), display_rows, get_theme())
    for col_index, label in enumerate(GROUP_HEADERS, start=1):
        ws.column_dimensions[get_column_letter(col_index)].width = widths.get(label, 0.0)


def export_groups_xlsx(
    groups: Sequence[RootCauseGroup],
    path: str | Path,
    *,
    records: Optional[Sequence[FlowRecord]] = None,
) -> Path:
    """导出根因组表；超过 200 行按接口编码分 sheet。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lookup = _record_lookup(records)
    wb = Workbook()
    wb.remove(wb.active)

    if len(groups) > MAX_ROWS_PER_SHEET:
        by_code: dict[str, list[RootCauseGroup]] = defaultdict(list)
        for group in groups:
            by_code[str(group.interface_code)].append(group)
        used: set[str] = set()
        for code in sorted(by_code):
            _write_group_sheet(wb, _safe_sheet_name(code, used), by_code[code], lookup)
    else:
        _write_group_sheet(wb, _safe_sheet_name("根因组表", set()), list(groups), lookup)

    wb.save(path)
    return path


# --------------------------------------------------------------------------
# 2) 证据行 csv
# --------------------------------------------------------------------------
def export_evidence_csv(
    groups: Sequence[RootCauseGroup],
    path: str | Path,
    *,
    records: Optional[Sequence[FlowRecord]] = None,
) -> Path:
    """逐条证据带行号、状态码原值与取回键；BOM 头方便 WPS 直接打开。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lookup = _record_lookup(records)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(EVIDENCE_HEADERS)
        for group in groups:
            for ref in group.evidence_refs:
                rec = lookup.get((ref.trace_id, ref.log_line)) or lookup.get(ref.cache_key)
                writer.writerow([
                    str(group.group_id),
                    str(ref.trace_id),
                    int(ref.log_line),
                    str(group.interface_code),
                    str(rec.raw_status) if rec is not None else "",
                    str(rec.error_code if rec is not None else group.error_code),
                    _summarize(rec.error_message) if rec is not None else "",
                    str(ref.raw_sha256),
                    str(ref.cache_key),
                ])
    return path


# --------------------------------------------------------------------------
# 3) 原文取回索引 csv
# --------------------------------------------------------------------------
def export_raw_index(
    groups: Sequence[RootCauseGroup],
    path: str | Path,
) -> Path:
    """按组聚合取回键与 sha256，写明取回命令用法。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(RAW_INDEX_HEADERS)
        for group in groups:
            for ref in group.evidence_refs:
                writer.writerow([
                    str(group.group_id),
                    str(group.interface_code),
                    str(ref.trace_id),
                    str(ref.cache_key),
                    str(ref.raw_sha256),
                    f"fault-triage retrieve --cache-key {ref.cache_key}",
                ])
    return path


def _md_table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(str(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        values = [str(v).replace("|", "\\|").replace("\n", " ") for v in row]
        lines.append("| " + " | ".join(values) + " |")
    return lines


# --------------------------------------------------------------------------
# 4) 取证包 md
# --------------------------------------------------------------------------
def export_pack_md(
    batch_id: str,
    window_start: str,
    window_end: str,
    groups: Sequence[RootCauseGroup],
    path: str | Path,
    *,
    command: str = "fault-triage triage --input <file> --out out/",
    stats: Optional[Mapping[str, Any]] = None,
    records: Optional[Sequence[FlowRecord]] = None,
) -> Path:
    """人看的一页：五区块 + 页首批次号 / 时间窗 / 生成命令。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lookup = _record_lookup(records)
    group_rows = _group_rows(groups, lookup)
    stats = dict(stats or {})

    lines: list[str] = [
        f"# 取证包 / {batch_id}",
        "",
        f"- 批次号：{batch_id}",
        f"- 时间窗：{window_start} ~ {window_end}",
        f"- 生成命令：`{command}`",
        "",
        "## 根因组表",
        "",
    ]
    lines.extend(_md_table(GROUP_HEADERS, ([row[h] for h in _GROUP_KEYS] for row in group_rows)))

    lines.extend(["", "## 证据行", ""])
    evidence_rows = [
        [
            group.group_id, ref.trace_id, ref.log_line, group.interface_code,
            (lookup.get((ref.trace_id, ref.log_line)) or lookup.get(ref.cache_key)).raw_status
            if ((lookup.get((ref.trace_id, ref.log_line)) or lookup.get(ref.cache_key)) is not None) else "",
            (lookup.get((ref.trace_id, ref.log_line)) or lookup.get(ref.cache_key)).error_code
            if ((lookup.get((ref.trace_id, ref.log_line)) or lookup.get(ref.cache_key)) is not None) else group.error_code,
            _first_message(group, lookup), ref.raw_sha256, ref.cache_key,
        ]
        for group in groups
        for ref in group.evidence_refs
    ]
    lines.extend(_md_table(EVIDENCE_HEADERS, evidence_rows))

    lines.extend(["", "## 原文索引", ""])
    index_rows = [
        [group.group_id, group.interface_code, ref.trace_id, ref.cache_key,
         ref.raw_sha256, f"fault-triage retrieve --cache-key {ref.cache_key}"]
        for group in groups
        for ref in group.evidence_refs
    ]
    lines.extend(_md_table(RAW_INDEX_HEADERS, index_rows))

    lines.extend(["", "## 归因草稿", ""])
    for group, row in zip(groups, group_rows):
        draft = row["attribution_draft"] or "归因草稿未生成（模型不可达或未判定）"
        lines.append(f"- {group.group_id}（{group.interface_code}）：{draft}")

    total = int(stats.get("total", 0))
    kept = int(stats.get("kept", 0))
    offloaded = int(stats.get("offloaded", 0))
    quarantined = int(stats.get("quarantined", 0))
    ratio = float(stats.get("compression_ratio", offloaded / total if total else 0.0))
    lines.extend([
        "",
        "## 压缩比统计",
        "",
        f"- 输入行数：{total}",
        f"- 保留行数：{kept}",
        f"- 仅留取回键行数（offloaded）：{offloaded}",
        f"- 隔离行数：{quarantined}",
        f"- 根因组数：{stats.get('groups', len(groups))}",
        f"- 压缩比：{ratio:.3f}",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# 5) model_calls.jsonl
# --------------------------------------------------------------------------
def export_model_calls(
    entries: Iterable[Mapping[str, Any]],
    path: str | Path,
) -> Path:
    """模型调用留痕：每行都有 verdict 字段，缺项补空不静默丢字段。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for entry in entries:
            row = dict(entry)
            row.setdefault("model", "")
            row.setdefault("request_id", "")
            row.setdefault("prompt_sha256", "")
            row.setdefault("prompt_tokens", 0)
            row.setdefault("completion_tokens", 0)
            row.setdefault("latency_ms", 0)
            row.setdefault("verdict", "")
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    return path


# --------------------------------------------------------------------------
# 出包编排：暂存 → 自检 → 落位
# --------------------------------------------------------------------------
def export_evidence_pack(
    batch_dir: str | Path,
    *,
    batch_id: str,
    groups: Sequence[RootCauseGroup],
    records: Optional[Sequence[FlowRecord]] = None,
    model_calls: Iterable[Mapping[str, Any]] = (),
    inputs: Sequence[str | Path] = (),
    input_lines: int = 0,
    window_start: str = "",
    window_end: str = "",
    command: str = "fault-triage triage --input <file> --out out/",
    stats: Optional[Mapping[str, Any]] = None,
) -> dict[str, Path]:
    """写六件套 + 台账；出包前残留自检不可绕过，命中则删暂存目录并抛错。"""
    batch_dir = Path(batch_dir)
    staging = batch_dir.parent / f".staging-{batch_dir.name}-{uuid.uuid4().hex[:8]}"
    staging.mkdir(parents=True, exist_ok=True)
    try:
        # 目标目录若已有内容（可能被人工放入敏感文件），同样先自检。
        assert_clean_export_dir(batch_dir)

        groups_xlsx = export_groups_xlsx(groups, staging / "groups.xlsx", records=records)
        evidence_csv = export_evidence_csv(groups, staging / "evidence.csv", records=records)
        raw_index = export_raw_index(groups, staging / "原文索引.csv")
        pack_md = export_pack_md(
            batch_id, window_start, window_end, groups, staging / "取证包.md",
            command=command, stats=stats, records=records,
        )
        calls_jsonl = export_model_calls(model_calls, staging / "model_calls.jsonl")
        artifacts = [groups_xlsx, evidence_csv, raw_index, pack_md, calls_jsonl]
        write_manifest(
            staging,
            batch_id=batch_id,
            window_start=window_start,
            window_end=window_end,
            input_files=inputs,
            input_lines=input_lines,
            artifact_files=artifacts,
        )
        write_batch_state(
            staging / "batch_state.json", groups,
            batch_id=batch_id, window_start=window_start, window_end=window_end,
        )

        assert_clean_export_dir(staging)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    batch_dir.mkdir(parents=True, exist_ok=True)
    produced: dict[str, Path] = {}
    try:
        for file in sorted(staging.iterdir()):
            target = batch_dir / file.name
            shutil.move(str(file), str(target))
            produced[file.name] = target
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return produced
