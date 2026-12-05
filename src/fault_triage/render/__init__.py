"""渲染层：终端输出与取证包正文。

- :mod:`fault_triage.render.terminal` —— 终端分组清单与七态（默认 / 加载 / 空 /
  错 / 禁用 / 悬停 / 焦点），色值与版面全部取自 ``tokens.json`` 的 ``terminal.*``；
- :mod:`fault_triage.render.report` —— 取证包正文（markdown）骨架，五个区块：
  根因组表 / 证据行 / 原文取回索引 / 归因草稿 / 压缩比统计。

两个渲染器都**只吃准备好的结构**，不碰取数与判定：业务层算完数据交给它们，
它们负责「让人一眼看懂」，不推进任何状态。
"""

from __future__ import annotations

from .report import render_report
from .terminal import (
    TERMINAL_STATES,
    TerminalRenderer,
    display_width,
    pad_display,
    supports_unicode,
    truncate_display,
)

__all__ = [
    "TERMINAL_STATES",
    "TerminalRenderer",
    "display_width",
    "pad_display",
    "supports_unicode",
    "truncate_display",
    "render_report",
]
