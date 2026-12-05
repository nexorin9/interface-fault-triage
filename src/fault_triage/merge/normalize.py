"""报文模板归一器（规则 R4）。

四类占位符固定为 ``<NUM>`` / ``<TS>`` / ``<UUID>`` / ``<HEX>``，**单次扫描**
完成，不做多轮替换（避免把上一轮生成的占位符再次归一）。

归一只改副本不改原文：每个结果都带回原始串与替换区间 ``span_map``，人工
随时能 ``restore()`` 回逐字原文——这是「每条结论带原文锚点」在归并层的落地。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "PLACEHOLDERS",
    "Span",
    "NormalizedText",
    "normalize",
]

#: 占位符类型 → 字面量。
PLACEHOLDERS = {
    "UUID": "<UUID>",
    "TS": "<TS>",
    "HEX": "<HEX>",
    "NUM": "<NUM>",
}

# 顺序即优先级：UUID → 时间戳 → 十六进制 → 数字。
# - 时间戳同时覆盖 ISO（T / 空格分隔、Z / ±HH:MM 时区、小数秒）与非 ISO
#   日期形态（YYYY/MM/DD、MM/DD/YYYY）；
# - HEX 支持 0x 前缀与裸十六进制（至少 8 位且含字母），避免把纯数字串吞掉；
# - NUM 覆盖负数、正数、小数与科学计数法；前置 lookbehind 防止把
#   HIS-002 / GOLD-TR-000001 这类业务标识符的片段误当数字。
_PATTERN = re.compile(
    r"(?P<UUID>\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b)"
    r"|(?P<TS>"
    r"\d{4}-\d{1,2}-\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|\d{4}/\d{1,2}/\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?"
    r"|\d{1,2}/\d{1,2}/\d{4}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?"
    r")"
    r"|(?P<HEX>0[xX][0-9a-fA-F]+|\b(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{8,}\b)"
    r"|(?P<NUM>(?<![A-Za-z0-9_-])[-+]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
)


@dataclass(frozen=True)
class Span:
    """一处替换的区间；``start`` / ``end`` 是**归一模板**中的字符下标。"""

    start: int
    end: int
    placeholder: str
    raw: str


@dataclass(frozen=True)
class NormalizedText:
    """归一结果：原串 + 模板 + 可还原原文的替换区间。"""

    raw: str
    template: str
    span_map: tuple[Span, ...] = ()

    def restore(self) -> str:
        """把占位符逐处还原为原文，结果逐字等于 ``raw``。"""
        text = self.template
        for span in reversed(self.span_map):
            text = text[: span.start] + span.raw + text[span.end :]
        return text

    def to_dict(self) -> dict[str, object]:
        return {
            "raw": self.raw,
            "template": self.template,
            "span_map": [s.__dict__ for s in self.span_map],
        }


def normalize(text: str) -> NormalizedText:
    """单次扫描归一 ``text``，返回可回指原文的 ``NormalizedText``。"""
    pieces: list[str] = []
    spans: list[Span] = []
    last = 0
    template_pos = 0

    for match in _PATTERN.finditer(text):
        prefix = text[last : match.start()]
        pieces.append(prefix)
        template_pos += len(prefix)

        kind = match.lastgroup
        if kind is None or kind not in PLACEHOLDERS:
            continue  # 理论上不可达；保底不改写原文
        placeholder = PLACEHOLDERS[kind]
        raw_piece = match.group(0)
        spans.append(Span(template_pos, template_pos + len(placeholder), placeholder, raw_piece))
        pieces.append(placeholder)
        template_pos += len(placeholder)
        last = match.end()

    pieces.append(text[last:])
    return NormalizedText(raw=text, template="".join(pieces), span_map=tuple(spans))
