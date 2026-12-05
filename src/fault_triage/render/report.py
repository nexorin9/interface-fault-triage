"""取证包正文渲染器（markdown 骨架）。

取证包里给**人看**的那一页就是这份正文：根因组表、证据行、原文取回索引、
归因草稿、压缩比统计五个区块，页首写批次号、时间窗与生成命令——厂商与主管
拿着这一页就能逐条复核，不用回头翻日志。

**本模块只排版，不判定**：输入是已经算好的分组、证据行与统计，输出是一段
markdown 文本。确定性输出（不写生成时刻）是为了前后对拍——同一批输入两次
渲染必须逐字相同。

完整导出（六件套落盘）由后续导出任务落地；本模块先把骨架与版式定死。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Iterable, Mapping, Optional, Sequence

from .terminal import STATE_LABEL

__all__ = [
    "REPORT_BLOCKS",
    "render_report",
    "escape_cell",
]

#: 取证包正文的五个区块（顺序固定，测试按这张表断言）。
REPORT_BLOCKS = (
    "根因组",
    "证据行",
    "原文取回索引",
    "归因草稿",
    "压缩比统计",
)

#: 证据行表格里长文本的截断长度（单元格内不再换行，超出部分以省略号收尾）。
_CELL_MAX = 120


def escape_cell(value: Any) -> str:
    """把任意取值转成能安全放进 markdown 单元格的文本。

    竖线与换行会破表格，一律替换掉——原始内容在原文库里，取回键可回指。
    """
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\\", "\\\\").replace("|", "\\|")
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    if len(text) > _CELL_MAX:
        text = text[: _CELL_MAX - 1] + "…"
    return text.strip()


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    """拼一张 markdown 表。"""
    lines = [
        "| " + " | ".join(escape_cell(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(escape_cell(cell) for cell in row) + " |")
    return lines


def _fmt_number(value: Any) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


def _get(group: Any, name: str, default: Any = "") -> Any:
    """取组上的一个字段（对象与映射都能取；枚举取 ``.value``）。"""
    if isinstance(group, Mapping):
        value = group.get(name, default)
    else:
        value = getattr(group, name, default)
    if value is None:
        return default
    if isinstance(value, Enum):
        return value.value
    return value


def _first_ref(group: Any, attribute: str) -> str:
    """组内首条证据的某个字段（行号 / 取回键）。"""
    refs = _get(group, "evidence_refs", []) or []
    for ref in refs:
        if isinstance(ref, Mapping):
            value = ref.get(attribute, "")
        else:
            value = getattr(ref, attribute, "")
        if value:
            return value
    return ""


def _state_label(group: Any) -> str:
    """状态文案（中文，院内口语）；未知状态原样显示，不猜。"""
    state = str(_get(group, "state", ""))
    return STATE_LABEL.get(state, state)


def _fmt_percent(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return str(value)


def render_report(
    batch_id: str,
    groups: Sequence[Any],
    evidence_rows: Sequence[Mapping[str, Any]],
    window_start: str = "",
    window_end: str = "",
    command: str = "",
    counts: Optional[Mapping[str, Any]] = None,
    model_calls: Optional[Sequence[Mapping[str, Any]]] = None,
) -> str:
    """渲染取证包正文（markdown）。

    参数
    ----
    batch_id:
        批次号（输入文件名 + 输入指纹前 8 位）。
    groups:
        根因组序列，元素为 :class:`~fault_triage.models.RootCauseGroup` 或等价的
        映射（``group_id`` / ``interface_code`` / ``error_code`` / ``state`` …）。
    evidence_rows:
        证据行序列，元素为映射，字段与 ``evidence.csv`` 一致。
    window_start / window_end:
        本批时间窗（UTC ISO8601）。
    command:
        生成这条命令的调用方式，写在页首方便复现。
    counts:
        统计摘要（``total`` / ``kept`` / ``offloaded`` / ``quarantined`` …）。
    model_calls:
        模型调用留痕；给出后归因草稿区块会标出未生成草稿的组。
    """
    counts = dict(counts or {})
    lines: list[str] = []

    # ---- 页首：批次身份与复现方式 -------------------------------------
    lines.append(f"# 接口故障取证包 · {batch_id}")
    lines.append("")
    lines.append(f"- 批次号：`{batch_id}`")
    if window_start or window_end:
        lines.append(f"- 时间窗：`{window_start or '—'}` ~ `{window_end or '—'}`")
    lines.append(f"- 根因组：{len(groups)} 组；证据行：{len(evidence_rows)} 条")
    if command:
        lines.append(f"- 生成命令：`{command}`")
    lines.append("")

    # ---- 一、根因组表 ---------------------------------------------------
    lines.append("## 一、根因组")
    lines.append("")
    group_rows = []
    for group in groups:
        first_line = _first_ref(group, "log_line") or _get(group, "first_source_line_no", "")
        first_key = _first_ref(group, "cache_key") or _get(group, "first_cache_key", "")
        group_rows.append(
            [
                _get(group, "group_id", ""),
                _get(group, "interface_code", ""),
                _get(group, "error_code", "") or "（空）",
                _state_label(group),
                _get(group, "evidence_count", 0),
                first_line,
                first_key,
            ]
        )
    if group_rows:
        lines += _table(
            ["组号", "接口编码", "错误码", "状态", "证据条数", "首行", "取回键"], group_rows
        )
    else:
        lines.append("本批无异常行，未生成根因组。")
    lines.append("")

    # ---- 二、证据行 -----------------------------------------------------
    lines.append("## 二、证据行")
    lines.append("")
    lines.append("本区块列支撑根因组的异常行；全部入站记录（含成功行）见 `evidence.csv`。")
    lines.append("")
    evidence_table = []
    for row in evidence_rows:
        evidence_table.append(
            [
                row.get("group_id", ""),
                row.get("source_line_no", ""),
                row.get("trace_id", ""),
                row.get("interface_code", ""),
                row.get("status", ""),
                row.get("error_code", "") or "（空）",
                row.get("error_message", ""),
                row.get("raw_sha256", ""),
            ]
        )
    if evidence_table:
        lines += _table(
            ["组号", "行号", "trace_id", "接口编码", "状态", "错误码", "错误消息", "原文指纹"],
            evidence_table,
        )
    else:
        lines.append("本批无证据行。")
    lines.append("")

    # ---- 三、原文取回索引 ------------------------------------------------
    lines.append("## 三、原文取回索引")
    lines.append("")
    lines.append("厂商按取回键逐字取回原始报文，可用 `sha256sum` 与指纹互验：")
    lines.append("")
    lines.append("```bash")
    lines.append("fault-triage retrieve --cache-key sha256:<前 8 位…后 4 位> --state state/")
    lines.append("```")
    lines.append("")
    index_rows = []
    for row in evidence_rows:
        cache_key = row.get("cache_key", "")
        if not cache_key:
            continue
        index_rows.append(
            [
                row.get("group_id", ""),
                row.get("source_line_no", ""),
                row.get("raw_sha256", ""),
                cache_key,
            ]
        )
    if index_rows:
        lines += _table(["组号", "行号", "原文指纹 sha256", "取回键"], index_rows)
    else:
        lines.append("本批无原文索引。")
    lines.append("")

    # ---- 四、归因草稿 ----------------------------------------------------
    lines.append("## 四、归因草稿")
    lines.append("")
    draft_lines = []
    for group in groups:
        group_id = _get(group, "group_id", "")
        draft = _get(group, "attribution_draft", "") or _get(group, "rationale", "")
        if draft:
            draft_lines.append(f"- **{group_id}**：{draft}")
        else:
            draft_lines.append(
                f"- **{group_id}**：归因草稿未生成（模型不可达，已退回确定性归并，待人工归并）"
            )
    if draft_lines:
        lines += draft_lines
    else:
        lines.append("本批无根因组，无归因草稿。")
    if model_calls:
        lines.append("")
        lines.append(f"模型调用留痕：{len(model_calls)} 次（明细见 `model_calls.jsonl`）。")
    lines.append("")

    # ---- 五、压缩比统计 ---------------------------------------------------
    lines.append("## 五、压缩比统计")
    lines.append("")
    stats = [
        ["总行数", _fmt_number(counts.get("total"))],
        ["保留行数（原文内联）", _fmt_number(counts.get("kept"))],
        ["只留取回键行数", _fmt_number(counts.get("offloaded"))],
        ["隔离行数（脏行/截断行）", _fmt_number(counts.get("quarantined"))],
        ["异常行数", _fmt_number(counts.get("error_rows"))],
        ["异常行保留率", _fmt_percent(counts.get("error_retention_rate"))],
        ["原文取回键数", _fmt_number(counts.get("cache_keys"))],
    ]
    raw_bytes = counts.get("raw_bytes")
    inline_bytes = counts.get("inline_bytes")
    if raw_bytes:
        ratio = (float(raw_bytes) / float(inline_bytes)) if inline_bytes else None
        stats.append(["原文总字节", _fmt_number(raw_bytes)])
        stats.append(["包内内联字节", _fmt_number(inline_bytes)])
        stats.append(["体积压缩比", _fmt_number(ratio) if ratio else "—"])
    lines += _table(["口径", "数值"], stats)
    lines.append("")
    lines.append("> 口径说明：只留取回键的行**没有丢**，原文在本机原文库里，按取回键可逐字取回。")
    lines.append("")

    return "\n".join(lines)
