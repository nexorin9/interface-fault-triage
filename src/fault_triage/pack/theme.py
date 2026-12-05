"""导出表格的样式映射。

取证包里的根因组表要在院内 WPS / Excel 里直接看，所以「好看」的标准不是
浏览器，而是那张表：**表头冻结、数字右对齐、状态有色块、sha256 等宽**。

所有色值、字号、边框、填充一律从项目根 ``tokens.json`` 取（经
:mod:`fault_triage.theme` 读取），本模块不允许出现裸色值与裸字号。

表面口径：表格走浅色医院色板（``color.*``），与终端深色表面互不干扰——
同一份取证包里，终端那段是给人看进度的，xlsx 那张是给厂商逐条复核的。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ..theme import Theme, get_theme

__all__ = [
    "STATE_COLORS",
    "MONO_COLUMNS",
    "NUMERIC_COLUMNS",
    "argb",
    "header_font",
    "header_fill",
    "body_font",
    "mono_font",
    "state_fill",
    "state_font",
    "cell_border",
    "number_alignment",
    "text_alignment",
    "header_alignment",
    "column_widths",
    "is_mono_column",
    "is_numeric_column",
    "apply_skeleton",
]

#: 根因组状态 → (底色键, 文字色键)。状态同时用文字表达，颜色只是辅助（WCAG 1.4.1）。
STATE_COLORS = {
    "collected": ("surface-muted", "text-muted"),
    "merged_candidate": ("info", "on-info"),
    "pending_manual_merge": ("warning", "on-warning"),
    "confirmed": ("primary", "on-primary"),
    "pending_writeback": ("danger", "on-danger"),
    "ticket_opened": ("success", "on-success"),
    "vendor_ack": ("success", "on-success"),
}


def argb(hex_color: str) -> str:
    """``#RRGGBB`` → openpyxl 认的 ``FFRRGGBB``。"""
    return "FF" + hex_color.lstrip("#").upper()


def _theme() -> Theme:
    return get_theme()


def header_font() -> Font:
    """表头字：语义色板的正文色 + 半粗 + 表格字号。"""
    theme = _theme()
    return Font(
        name=theme.font_family("sans"),
        size=theme.font_pt("sm"),
        bold=True,
        color=argb(theme.color("text")),
    )


def header_fill() -> PatternFill:
    """表头底：弱化的中性面，不用主色大色块（基线 §四）。"""
    theme = _theme()
    return PatternFill(fill_type="solid", start_color=argb(theme.color("surface-muted")))


def body_font() -> Font:
    """表体字。"""
    theme = _theme()
    return Font(
        name=theme.font_family("sans"),
        size=theme.font_pt("sm"),
        color=argb(theme.color("text")),
    )


def mono_font() -> Font:
    """等宽字：sha256 / 取回键这类逐字要能对上的列。"""
    theme = _theme()
    return Font(
        name=theme.font_family("mono"),
        size=theme.font_pt("sm"),
        color=argb(theme.color("text-muted")),
    )


def state_fill(state: str) -> PatternFill:
    """状态色块：按状态取语义色；未知状态退回中性面，不猜。"""
    theme = _theme()
    fill_key, _ = STATE_COLORS.get(state, ("surface-muted", "text-muted"))
    return PatternFill(fill_type="solid", start_color=argb(theme.color(fill_key)))


def state_font(state: str) -> Font:
    """状态文字：与色块配套的前景色，保证文字本身仍达对比度。"""
    theme = _theme()
    _, text_key = STATE_COLORS.get(state, ("surface-muted", "text-muted"))
    return Font(
        name=theme.font_family("sans"),
        size=theme.font_pt("sm"),
        bold=True,
        color=argb(theme.color(text_key)),
    )


def cell_border() -> Border:
    """单元格边框：1px 分隔线级别（基线 §四）。"""
    theme = _theme()
    side = Side(style="thin", color=argb(theme.color("border")))
    return Border(left=side, right=side, top=side, bottom=side)


def number_alignment() -> Alignment:
    """数值列：右对齐（配合等宽字体看齐）。"""
    theme = _theme()
    return Alignment(horizontal="right", vertical="center", wrap_text=False)


def text_alignment(wrap: bool = True) -> Alignment:
    """文本列：左对齐，长文本按需换行。"""
    theme = _theme()
    return Alignment(horizontal="left", vertical="top", wrap_text=wrap)


def header_alignment() -> Alignment:
    """表头：左对齐 + 垂直居中 + 不换行。"""
    theme = _theme()
    return Alignment(horizontal="left", vertical="center", wrap_text=False)


def column_widths(headers: list[str], rows: list[dict], theme: Optional[Theme] = None) -> dict[str, float]:
    """按表头与内容长度给列宽（Excel 字符宽度单位）。

    宽度不写死：每列取「表头长度」与「内容最长长度」的较大者，再夹在
    一个合理区间里，避免一列特别长的错误消息把整张表撑变形。区间值取自
    令牌 ``table.*``。
    """
    theme = theme or _theme()
    min_width = float(theme.table_layout("column-width-min"))
    max_width = float(theme.table_layout("column-width-max"))
    pad = float(theme.table_layout("column-width-pad"))
    sample = int(theme.table_layout("column-width-sample"))
    widths: dict[str, float] = {}
    for header in headers:
        longest = 0
        for row in rows:
            longest = max(longest, len(str(row.get(header, "") or "")))
        raw = max(len(header), min(longest, sample))
        widths[header] = max(min_width, min(max_width, float(raw) + pad))
    return widths


# --------------------------------------------------------------------------
# 列角色：哪些列走等宽字、哪些列右对齐
# --------------------------------------------------------------------------
#: 逐字要能对上的列：指纹、取回键、组指纹、幂等键。
MONO_COLUMNS = frozenset(
    {"raw_sha256", "cache_key", "group_fp", "idempotency_key", "prompt_sha256"}
)

#: 数值列：右对齐 + 等宽数字，看齐才好比大小。
NUMERIC_COLUMNS = frozenset(
    {
        "evidence_count",
        "source_line_no",
        "log_line",
        "log_offset",
        "latency_ms",
        "source_byte_offset",
        "line_count",
    }
)

_MONO_HINTS = ("sha256", "cache_key", "_fp", "idempotency")
_NUMERIC_HINTS = ("_count", "count", "line_no", "log_line", "latency_ms", "offset", "bytes")


def is_mono_column(header: str) -> bool:
    """该列是否走等宽字体（指纹、取回键这类逐字要比对的列）。"""
    name = (header or "").strip().lower()
    if name in MONO_COLUMNS:
        return True
    return any(hint in name for hint in _MONO_HINTS)


def is_numeric_column(header: str) -> bool:
    """该列是否右对齐（数值列）。"""
    name = (header or "").strip().lower()
    if name in NUMERIC_COLUMNS:
        return True
    return any(hint in name for hint in _NUMERIC_HINTS)


def _body_font_for(header: str) -> Font:
    """按列角色取表体字。"""
    return mono_font() if is_mono_column(header) else body_font()


def _alignment_for(header: str) -> Alignment:
    """按列角色取对齐：数值右对齐，文本左对齐并按需换行。"""
    if is_numeric_column(header):
        return number_alignment()
    return text_alignment()


def apply_skeleton(
    ws: Any,
    headers: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    state_column: Optional[str] = None,
    freeze: bool = True,
    start_row: int = 1,
) -> None:
    """把导出表的**灰度骨架**铺到工作表上。

    骨架 = 结构与样式，不含业务判断：表头冻结、列宽按内容长度给、表头弱化底色、
    数值列右对齐、指纹列等宽、状态列有色块、每行有底高。

    所有样式值来自 ``tokens.json``（经本模块的映射函数），这里不出现裸色值与
    裸字号。列宽与行高取自令牌 ``table.*``。
    """
    theme = _theme()
    border = cell_border()
    widths = column_widths(list(headers), list(rows), theme)
    header_height = float(theme.table_layout("header-row-height"))
    body_height = float(theme.table_layout("row-height"))

    for col_index, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_index, value=header)
        cell.font = header_font()
        cell.fill = header_fill()
        cell.alignment = header_alignment()
        cell.border = border
    ws.row_dimensions[start_row].height = header_height

    for offset, row in enumerate(rows, start=1):
        excel_row = start_row + offset
        for col_index, header in enumerate(headers, start=1):
            cell = ws.cell(row=excel_row, column=col_index, value=row.get(header, ""))
            cell.font = _body_font_for(header)
            cell.alignment = _alignment_for(header)
            cell.border = border
        ws.row_dimensions[excel_row].height = body_height

    for col_index, header in enumerate(headers, start=1):
        letter = get_column_letter(col_index)
        ws.column_dimensions[letter].width = widths.get(header, 0.0)

    if freeze:
        ws.freeze_panes = f"A{start_row + 1}"

    if state_column and state_column in list(headers):
        col_index = list(headers).index(state_column) + 1
        for offset, row in enumerate(rows, start=1):
            excel_row = start_row + offset
            state = str(row.get(state_column, "") or "")
            cell = ws.cell(row=excel_row, column=col_index)
            cell.fill = state_fill(state)
            cell.font = state_font(state)
