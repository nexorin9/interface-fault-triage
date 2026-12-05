"""任务 42：导出模块源码不出现裸色值 / 裸字号字面量。"""

from __future__ import annotations

import re
from pathlib import Path

import fault_triage.pack.evidence_pack as evidence_pack
import fault_triage.pack.theme as theme_module


def _bare_colors(source: str) -> list[str]:
    patterns = (
        r"#[0-9a-fA-F]{6}\b",
        r"#[0-9a-fA-F]{3}\b",
        r"\bFF[0-9A-F]{6}\b",
        r"\b0x[0-9a-fA-F]{6}\b",
    )
    hits: list[str] = []
    for pattern in patterns:
        hits.extend(match.group(0) for match in re.finditer(pattern, source))
    return hits


def test_export_module_has_no_bare_color_literal():
    for module in (evidence_pack, theme_module):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert _bare_colors(source) == [], f"{module.__name__} 含裸色值"


def test_export_module_has_no_bare_font_size_number():
    """字号只能来自 theme.font_pt()，不写死 11 / 12 这类裸字号。"""
    source = Path(evidence_pack.__file__).read_text(encoding="utf-8")
    assert not re.search(r"Font\s*\([^)]*\bsize\s*=\s*\d", source)
    assert "font_pt(" not in source or "theme" in source  # 字号映射归 theme 管
