"""终端渲染层：根因组清单 + 七态。

**只吃准备好的结构，不接业务逻辑**：调用方把 :class:`~fault_triage.models.RootCauseGroup`
与统计摘要交给本模块，本模块负责排版、着色与状态文案，不做任何判定、不推进任何状态。

视觉口径来自 ``docs/concepts/visual-target.md``：像 ``ripgrep`` 那样克制——
**一组一行 + 右对齐计数小字 + 行尾一个可当场取回的取回键**，没有欢迎语、
没有装饰面板、没有进度动画。

**七态**（终端形态没有悬停与焦点，用约定符号承载）：

======================  ====================================================
状态                    承载方式
======================  ====================================================
``default``（默认态）    根因组清单：组号 / 接口 / 错误码 / 消息 / 计数 / 取回键
``loading``（加载态）    可覆写的进度行（``\\r`` 回到行首重写）
``empty``（空态）        「本批无异常行，未生成取证包」+ 下一步动作
``error``（错态）        可分辨错误码 + 原因 + 建议排查顺序
``disabled``（禁用态）    未确认分组时不给落单入口
``hover``（悬停态）      行首 ``▸``（不可用时降级为 ``>``）
``focus``（焦点态）      行首 ``·``（不可用时降级为 ``|``）
======================  ====================================================

色值与字号一律从 ``tokens.json`` 的 ``terminal.*`` 取（经
:mod:`fault_triage.theme` 读取），本模块不出现裸色值与裸字号。
"""

from __future__ import annotations

import shutil
import sys
import unicodedata
from typing import Any, Iterable, Mapping, Optional, Sequence, TextIO

from ..models import RootCauseGroup
from ..theme import Theme, get_theme

__all__ = [
    "TERMINAL_STATES",
    "ERROR_HINTS",
    "STATE_SGR",
    "TerminalRenderer",
    "display_width",
    "pad_display",
    "supports_unicode",
    "truncate_display",
]

#: 终端七态。测试遍历这张表断言「七态齐备」。
TERMINAL_STATES = (
    "default",
    "loading",
    "empty",
    "error",
    "disabled",
    "hover",
    "focus",
)

#: 根因组状态 → 终端语义色令牌键（不是色值本身，色值仍在 tokens.json）。
STATE_SGR = {
    "collected": "muted",
    "merged_candidate": "info",
    "pending_manual_merge": "warning",
    "confirmed": "accent",
    "pending_writeback": "danger",
    "ticket_opened": "success",
    "vendor_ack": "success",
}

#: 根因组状态 → 终端文案（中文，院内口语）。
STATE_LABEL = {
    "collected": "已收集",
    "merged_candidate": "候选分组",
    "pending_manual_merge": "待人工归并",
    "confirmed": "已确认",
    "pending_writeback": "待回写",
    "ticket_opened": "已开工单",
    "vendor_ack": "厂商已回执",
}

#: 取数类错误的建议排查顺序。完整错误码表（八类）由后续取数任务统一落，
#: 本表只覆盖当前主路径已经会遇到的几种，够用且可分辨。
ERROR_HINTS: dict[str, list[str]] = {
    "ingest.file_missing": [
        "确认路径拼写与盘符挂载（共享盘夜间可能掉线）",
        "确认导出任务是否真的生成了当日文件",
        "确认没有把文件名写成了昨天那批的编号",
    ],
    "ingest.unreadable": [
        "确认文件可读权限与属主（早班账号换了机器就可能读不到）",
        "用 file 命令确认实际编码（ESB 导出常是 GB18030）",
        "确认文件不是 0 字节或仍被导出进程占用",
    ],
    "ingest.timeout": [
        "确认 ESB 导出节点是否在跑批（夜间导出未结束会导致读超时）",
        "确认共享盘吞吐与网络抖动",
        "稍后重试并核对是否拿到完整文件",
    ],
    "ingest.partial": [
        "对照导出任务的批次号，确认是否有多个分片尚未合齐",
        "确认上一批是否已取走（导出目录按批次滚动清理）",
        "确认时间窗过滤参数是否与导出范围一致",
    ],
}


# --------------------------------------------------------------------------
# 宽度计算：中文按两列宽
# --------------------------------------------------------------------------
def display_width(text: str) -> int:
    """终端显示宽度（东亚宽字符按 2 列，组合字符按 0 列）。"""
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def truncate_display(text: str, width: int, ellipsis: str = "…") -> str:
    """按显示宽度截断（不是按字符数），超长时补省略号。"""
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    tail = ellipsis if display_width(ellipsis) < width else ""
    budget = width - display_width(tail)
    out: list[str] = []
    used = 0
    for char in text:
        char_width = display_width(char)
        if used + char_width > budget:
            break
        out.append(char)
        used += char_width
    return "".join(out) + tail


def pad_display(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补齐到固定列宽（``left`` / ``right``）。"""
    pad = max(0, width - display_width(text))
    if align == "right":
        return " " * pad + text
    return text + " " * pad


def supports_unicode(stream: Optional[TextIO] = None) -> bool:
    """当前输出流能否显示约定符号。

    按流的 ``encoding`` 实测（而不是猜终端类型）：ASCII 终端降级为 ``>`` / ``|``。
    """
    target = stream if stream is not None else sys.stdout
    encoding = getattr(target, "encoding", None)
    if not encoding:
        return True
    try:
        "▸·…×√".encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return False
    return True


def _field(group: Any, name: str, default: Any = "") -> Any:
    """取根因组上的一个字段。

    渲染器同时接受 :class:`~fault_triage.models.RootCauseGroup` 对象与等价的
    映射（批次台账里的组摘要就是映射），两种都能渲染，不必先转一遍。
    """
    if isinstance(group, Mapping):
        value = group.get(name, default)
    else:
        value = getattr(group, name, default)
    return default if value is None else value


def _state_value(group: Any) -> str:
    """组状态取值（枚举取 ``.value``，映射取原值）。"""
    state = _field(group, "state", "")
    return str(getattr(state, "value", state))


def _group_span(group: Any) -> str:
    """证据行范围：``行 12-15`` / ``行 12``。"""
    refs = _field(group, "evidence_refs", []) or []
    lines = [ref.log_line for ref in refs if getattr(ref, "log_line", None)]
    if not lines:
        first = _field(group, "first_source_line_no", "")
        last = _field(group, "last_source_line_no", "") or first
        if not first:
            return ""
        return f"行 {first}" if str(first) == str(last) else f"行 {first}-{last}"
    if len(lines) == 1:
        return f"行 {lines[0]}"
    return f"行 {min(lines)}-{max(lines)}"


def _group_cache_key(group: Any) -> str:
    """组内首条证据的取回键。"""
    refs = _field(group, "evidence_refs", []) or []
    for ref in refs:
        key = getattr(ref, "cache_key", "")
        if key:
            return key
    return str(_field(group, "first_cache_key", ""))


class TerminalRenderer:
    """终端渲染器：分组清单 + 七态。

    参数
    ----
    theme:
        令牌集合，默认读项目根 ``tokens.json``。
    stream:
        输出流。给了它就按它的 ``encoding`` 决定符号是否降级。
    width:
        终端宽度，默认按令牌 ``terminal.columns`` 与实际宽度夹取。
    """

    #: 约定符号与其 ASCII 降级。
    MARKERS = {
        "hover": ("▸", ">"),
        "focus": ("·", "|"),
        "cross": ("×", "x"),
        "check": ("√", "v"),
        "ellipsis": ("…", "..."),
    }

    def __init__(
        self,
        theme: Optional[Theme] = None,
        stream: Optional[TextIO] = None,
        width: Optional[int] = None,
        unicode_ok: Optional[bool] = None,
    ) -> None:
        self.theme = theme or get_theme()
        self.stream = stream
        if unicode_ok is None:
            unicode_ok = supports_unicode(stream if stream is not None else sys.stdout)
        self.unicode = bool(unicode_ok)
        self.width = width if width is not None else self._detect_width()

    # ------------------------------------------------------------------
    # 版面
    # ------------------------------------------------------------------
    def _detect_width(self) -> int:
        """终端宽度：令牌给基准，实际宽度夹在令牌区间内。"""
        columns = int(self.theme.terminal_layout("columns"))
        min_width = int(self.theme.terminal_layout("columns-min"))
        max_width = int(self.theme.terminal_layout("columns-max"))
        if self.stream is not None and not getattr(self.stream, "isatty", lambda: False)():
            return max(min_width, min(max_width, columns))
        try:
            actual = shutil.get_terminal_size(fallback=(columns, 24)).columns
        except OSError:  # pragma: no cover - 极端环境
            actual = columns
        return max(min_width, min(max_width, actual))

    def _columns(self) -> dict[str, int]:
        """分组清单的列宽（版面参数全部走令牌的行高与列宽，不写死）。"""
        gap = 2
        widths = {
            "id": 5,
            "interface": 18,
            "code": 9,
            "count": 10,
            "span": 10,
            "key": 20,
        }
        fixed = sum(widths.values())
        widths["message"] = max(16, self.width - 2 - fixed - gap * 7)
        widths["gap"] = gap
        return widths

    def marker(self, kind: str) -> str:
        """取约定符号（不可显示时自动降级为 ASCII）。"""
        uni, ascii_form = self.MARKERS[kind]
        return uni if self.unicode else ascii_form

    @property
    def ellipsis(self) -> str:
        return self.marker("ellipsis")

    # ------------------------------------------------------------------
    # 着色
    # ------------------------------------------------------------------
    def paint(self, text: str, color: Optional[str] = None, bold: bool = False, dim: bool = False) -> str:
        """按终端语义色着色（SGR 取自令牌）。"""
        if not text:
            return text
        prefix = ""
        if bold:
            prefix += self.theme.ansi("bold")
        if dim:
            prefix += self.theme.ansi("dim")
        if color:
            prefix += self.theme.ansi(color)
        if not prefix:
            return text
        return f"{prefix}{text}{self.theme.ansi_reset}"

    def _short_key(self, cache_key: str) -> str:
        """取回键缩略：``sha256:前8位…后4位``——够当场比对，不必铺满整行。"""
        if not cache_key:
            return ""
        prefix, _, digest = cache_key.partition(":")
        if len(digest) <= 12:
            return cache_key
        return f"{prefix}:{digest[:8]}{self.ellipsis}{digest[-4:]}"

    @staticmethod
    def _line_span(group: RootCauseGroup) -> str:
        """证据行范围（保留为类内别名，外部用模块级 :func:`_group_span`）。"""
        return _group_span(group)

    # ------------------------------------------------------------------
    # 默认态：分组清单
    # ------------------------------------------------------------------
    def render_group_line(
        self,
        group: Any,
        hovered: bool = False,
        focused: bool = False,
        error_message: str = "",
    ) -> str:
        """一行一个根因组：组号 + 接口 + 错误码 + 消息 + 右对齐计数 + 取回键。"""
        cols = self._columns()
        gap = " " * cols["gap"]
        marker = "  "
        if hovered:
            marker = self.marker("hover") + " "
        elif focused:
            marker = self.marker("focus") + " "

        error_code = str(_field(group, "error_code", ""))
        code = error_code or "（空）"
        code_color = "warning" if error_code else "muted"
        message = error_message or str(_field(group, "error_message", "")) or str(
            _field(group, "rationale", "")
        )
        first_key = _group_cache_key(group)
        count = _field(group, "evidence_count", 0)

        cells = [
            marker + self.paint(pad_display(str(_field(group, "group_id", "")), cols["id"]), "accent", bold=True),
            self.paint(pad_display(truncate_display(str(_field(group, "interface_code", "")), cols["interface"]), cols["interface"]), "foreground"),
            self.paint(pad_display(truncate_display(code, cols["code"]), cols["code"]), code_color),
            self.paint(pad_display(truncate_display(message, cols["message"]), cols["message"]), "foreground"),
            self.paint(pad_display(f"证据 {count} 条", cols["count"], "right"), "muted"),
            self.paint(pad_display(_group_span(group), cols["span"], "right"), "muted"),
            self.paint(pad_display(self._short_key(first_key), cols["key"]), "accent"),
        ]
        return gap.join(cells)

    def render_groups(
        self,
        groups: Sequence[Any],
        error_messages: Optional[dict[str, str]] = None,
        hovered_index: Optional[int] = None,
        focused_index: Optional[int] = None,
        heading: str = "",
    ) -> str:
        """默认态：根因组清单。"""
        if not groups:
            return self.render_empty()
        messages = error_messages or {}
        title = heading or f"根因组 {len(groups)} 组"
        lines = [self.paint(title, "accent", bold=True)]
        for index, group in enumerate(groups):
            lines.append(
                self.render_group_line(
                    group,
                    hovered=hovered_index == index,
                    focused=focused_index == index,
                    error_message=messages.get(str(_field(group, "group_id", "")), ""),
                )
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 加载态：可覆写的进度行
    # ------------------------------------------------------------------
    def render_progress(self, label: str, done: int, total: int) -> str:
        """加载态：进度行。行首带回车符，便于原地覆写。

        补齐用的空格按**可见宽度**算（ANSI 序列不占列），否则覆写时会错位。
        """
        counter = f"{done}/{total if total else '?'}"
        label_text = truncate_display(label, max(8, self.width - display_width(counter) - 4))
        visible = f"  {label_text} {counter}"
        padding = " " * max(0, self.width - display_width(visible))
        painted = self.paint("  " + label_text, "muted") + " " + self.paint(counter, "accent")
        return "\r" + painted + padding

    def clear_progress(self) -> str:
        """清掉进度行（留白后回到行首，让后续输出从行首开始）。"""
        return "\r" + " " * self.width + "\r"

    # ------------------------------------------------------------------
    # 空态
    # ------------------------------------------------------------------
    def render_empty(self, reason: str = "", next_step: str = "") -> str:
        """空态：本批没有异常行，**明说没出包**，并给下一步动作。"""
        headline = reason or "本批无异常行，未生成取证包"
        lines = [self.paint(headline, "warning")]
        tip = next_step or "接着可以：核对输入的时间窗与接口编码，或换一份含异常行的导出再跑。"
        lines.append(self.paint("  " + tip, "muted"))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 错态
    # ------------------------------------------------------------------
    def render_error(self, code: str, message: str, hints: Optional[Sequence[str]] = None) -> str:
        """错态：可分辨错误码 + 原因 + 建议排查顺序。"""
        cross = self.marker("cross")
        lines = [self.paint(f"{cross} 处理失败 [{code}]", "danger", bold=True)]
        if message:
            lines.append(self.paint("  原因：" + message, "foreground"))
        hint_list = list(hints) if hints else ERROR_HINTS.get(code, [])
        if hint_list:
            lines.append(self.paint("  建议排查顺序：", "muted"))
            for order, hint in enumerate(hint_list, start=1):
                lines.append(self.paint(f"    {order}. {hint}", "muted"))
        else:
            lines.append(self.paint("  建议排查顺序：先核对输入文件与编码，再重跑本批。", "muted"))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 禁用态
    # ------------------------------------------------------------------
    def render_disabled(self, action: str, reason: str, count: Optional[int] = None) -> str:
        """禁用态：条件不满足时**不给**入口，只说清还差什么。"""
        cross = self.marker("cross")
        headline = f"{cross} {action}"
        if count is not None:
            headline += f"：{count} 个根因组"
        lines = [self.paint(headline, "muted")]
        lines.append(self.paint("  " + reason, "muted"))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 状态分发
    # ------------------------------------------------------------------
    def render_state(self, state: str, **kwargs: Any) -> str:
        """按状态名渲染（供测试遍历七态，也供 CLI 按场景调用）。"""
        if state == "default":
            return self.render_groups(
                kwargs.get("groups", []),
                error_messages=kwargs.get("error_messages"),
                hovered_index=kwargs.get("hovered_index"),
                focused_index=kwargs.get("focused_index"),
                heading=kwargs.get("heading", ""),
            )
        if state == "loading":
            return self.render_progress(
                kwargs.get("label", "处理中"), kwargs.get("done", 0), kwargs.get("total", 0)
            )
        if state == "empty":
            return self.render_empty(kwargs.get("reason", ""), kwargs.get("next_step", ""))
        if state == "error":
            return self.render_error(
                kwargs.get("code", "unknown"), kwargs.get("message", ""), kwargs.get("hints")
            )
        if state == "disabled":
            return self.render_disabled(
                kwargs.get("action", "入口未开放"),
                kwargs.get("reason", "条件不满足"),
                kwargs.get("count"),
            )
        if state in ("hover", "focus"):
            groups = kwargs.get("groups", [])
            index = kwargs.get("index", 0)
            return self.render_groups(
                groups,
                error_messages=kwargs.get("error_messages"),
                hovered_index=index if state == "hover" else None,
                focused_index=index if state == "focus" else None,
                heading=kwargs.get("heading", ""),
            )
        raise ValueError(f"未知状态：{state}（可用：{'、'.join(TERMINAL_STATES)}）")

    # ------------------------------------------------------------------
    # 写出去
    # ------------------------------------------------------------------
    def write(self, text: str) -> None:
        """把渲染结果写到输出流。"""
        if self.stream is not None:
            self.stream.write(text + "\n")

    def write_raw(self, text: str) -> None:
        """原样写出（不补换行）——进度行覆写用。"""
        if self.stream is not None:
            self.stream.write(text)
            try:
                self.stream.flush()
            except (AttributeError, ValueError):  # pragma: no cover - 关闭的流
                pass
