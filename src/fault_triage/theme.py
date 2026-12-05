"""视觉令牌读取层。

**唯一真源是项目根的 ``tokens.json``**：色值、字号、间距、圆角、阴影、动效时长
一律从那里取，本模块与 ``pack/theme.py`` 都不允许出现裸色值与裸字号。

令牌有两套表面：

* ``color.*`` —— 导出表格与文档表面（浅色医院色板，取 ``uis/UI_BASELINE.md``）；
* ``terminal.*`` —— 终端表面（深色，取 Phase 1 视觉目标卡）。

缺键时抛 :class:`TokenError`，错误信息写清缺哪个键、同层还有哪些键。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "TokenError",
    "Theme",
    "get_theme",
    "reload_theme",
    "TOKENS_ENV_VAR",
]

TOKENS_ENV_VAR = "FAULT_TRIAGE_TOKENS"

#: 语义四色（基线 §四）：状态专用，不得挪用为装饰。
SEMANTIC_COLOR_KEYS = ("success", "danger", "warning", "info")


class TokenError(RuntimeError):
    """令牌缺失或令牌文件不可读。"""


def _candidate_paths() -> list[Path]:
    """令牌文件候选位置（按优先级）。

    1. 环境变量 ``FAULT_TRIAGE_TOKENS``（院内部署可指向只读挂载的令牌文件）；
    2. 项目根 ``tokens.json``（源码布局下的默认位置）；
    3. 当前工作目录下的 ``tokens.json``。
    """
    candidates: list[Path] = []
    env = os.environ.get(TOKENS_ENV_VAR)
    if env:
        candidates.append(Path(env))
    # src/fault_triage/theme.py → 上溯两级即项目根
    candidates.append(Path(__file__).resolve().parents[2] / "tokens.json")
    candidates.append(Path.cwd() / "tokens.json")
    return candidates


@dataclass(frozen=True)
class Theme:
    """已加载的令牌集合。

    全部取值方法都走 :meth:`_dig`，缺键即报错，不返回兜底默认值——视觉令牌
    缺一个键就意味着界面会退回默认样式，那正是基线要防的事。
    """

    tokens: dict
    source: Path

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "Theme":
        """读取令牌文件。找不到或读不出时抛 :class:`TokenError`。"""
        candidates = [Path(path)] if path is not None else _candidate_paths()
        tried: list[str] = []
        for candidate in candidates:
            tried.append(str(candidate))
            if not candidate.is_file():
                continue
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise TokenError(f"令牌文件读不出来：{candidate}（{exc}）") from exc
            if not isinstance(raw, dict):
                raise TokenError(f"令牌文件结构不对：{candidate}（顶层应为对象）")
            return cls(tokens=raw, source=candidate)
        raise TokenError(
            "找不到令牌文件 tokens.json。已尝试：" + "、".join(tried)
            + f"；也可以用环境变量 {TOKENS_ENV_VAR} 指定绝对路径。"
        )

    # ------------------------------------------------------------------
    # 内部取值
    # ------------------------------------------------------------------
    def _dig(self, *path: str) -> Any:
        """按路径取值；缺键报错并列出同层可用键。"""
        node: Any = self.tokens
        for index, part in enumerate(path):
            if not isinstance(node, dict):
                raise TokenError(
                    f"令牌路径 {'.'.join(path)} 取不到：{'.'.join(path[:index]) or '(根)'}"
                    f" 不是对象，不能再取 {part!r}。"
                )
            if part not in node:
                available = "、".join(sorted(node)) or "(空)"
                raise TokenError(
                    f"令牌缺键：{'.'.join(path[: index + 1])}。"
                    f"同一层可用的键有：{available}。令牌文件：{self.source}"
                )
            node = node[part]
        return node

    # ------------------------------------------------------------------
    # 表格 / 文档表面
    # ------------------------------------------------------------------
    def color(self, name: str) -> str:
        """表格表面色值（``color.*``）。"""
        return str(self._dig("color", name))

    def font_size(self, name: str) -> str:
        """字号阶梯（``font.size.*``），返回带单位的值。"""
        return str(self._dig("font", "size", name))

    def font_pt(self, name: str) -> float:
        """字号阶梯的磅值（``font.pt.*``），供导出表格用。"""
        return float(self._dig("font", "pt", name))

    def font_family(self, name: str) -> str:
        """字体族（``font.family.*``）。"""
        return str(self._dig("font", "family", name))

    def font_weight(self, name: str) -> str:
        """字重（``font.weight.*``）。"""
        return str(self._dig("font", "weight", name))

    def line_height(self, name: str) -> str:
        """行高（``font.line-height.*``）。"""
        return str(self._dig("font", "line-height", name))

    def space(self, name: str) -> str:
        """间距栅格（``space.*``）。"""
        return str(self._dig("space", name))

    def radius(self, name: str) -> str:
        """圆角（``radius.*``）。"""
        return str(self._dig("radius", name))

    def shadow(self, name: str) -> str:
        """阴影（``shadow.*``），三级：卡片 / 浮层 / 模态。"""
        return str(self._dig("shadow", name))

    def motion(self, name: str) -> str:
        """动效时长（``motion.*``）。终端形态启用数为 0，四档只登记。"""
        return str(self._dig("motion", name))

    def table_layout(self, name: str) -> Any:
        """导出表格版面参数（``table.*``，如列宽区间、行高）。"""
        return self._dig("table", name)

    @property
    def motion_enabled(self) -> bool:
        """本形态是否启用动效。终端与导出表格形态为 False。"""
        return bool(self._dig("motion", "enabled"))

    # ------------------------------------------------------------------
    # 终端表面
    # ------------------------------------------------------------------
    def terminal_color(self, name: str) -> str:
        """终端表面色值（``terminal.color.*``）。"""
        return str(self._dig("terminal", "color", name))

    def terminal_sgr(self, name: str) -> str:
        """终端 SGR 参数（``terminal.sgr.*``），不含转义序列本身。"""
        return str(self._dig("terminal", "sgr", name))

    def ansi(self, name: str) -> str:
        """终端着色序列（``\\x1b[<sgr>m``），sgr 取自令牌。"""
        return f"\x1b[{self.terminal_sgr(name)}m"

    @property
    def ansi_reset(self) -> str:
        """终端复位序列，sgr 取自令牌。"""
        return self.ansi("reset")

    def terminal_layout(self, name: str) -> Any:
        """终端版面参数（``terminal.*``，如列宽、行高、缩进）。"""
        return self._dig("terminal", name)

    # ------------------------------------------------------------------
    # 断言与自检
    # ------------------------------------------------------------------
    def semantic_colors(self) -> dict:
        """语义四色（表格表面）。"""
        return {key: self.color(key) for key in SEMANTIC_COLOR_KEYS}

    def check_complete(self) -> None:
        """自检：主色与语义四色（两个表面）必须齐备，缺一即报错。

        ``fault-triage doctor`` 用它做环境体检。
        """
        missing: list[str] = []
        for key in ("primary",) + SEMANTIC_COLOR_KEYS:
            if key not in self._dig("color"):
                missing.append(f"color.{key}")
        for key in ("surface", "foreground", "accent") + SEMANTIC_COLOR_KEYS:
            if key not in self._dig("terminal", "color"):
                missing.append(f"terminal.color.{key}")
        for key in ("2xs", "xs", "sm", "base", "lg", "xl"):
            if key not in self._dig("font", "size"):
                missing.append(f"font.size.{key}")
        if missing:
            raise TokenError(
                "令牌不完整，缺少：" + "、".join(missing) + f"。令牌文件：{self.source}"
            )


@lru_cache(maxsize=1)
def get_theme() -> Theme:
    """进程内缓存的令牌集合。"""
    return Theme.load()


def reload_theme() -> Theme:
    """强制重新读取令牌文件（改了 tokens.json 之后用）。"""
    get_theme.cache_clear()
    return get_theme()
