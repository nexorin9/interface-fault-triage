"""令牌层自检。

三件事：

1. 令牌文件本身齐备——主色 + 语义四色 + 字号阶梯；
2. **源码里不出现裸色值与裸字号**（基线 §一「令牌先行」，唯一例外是 0 / 1px / 100%）；
3. 缺键时抛可读错误并指出缺哪个键，不静默用默认值顶替。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from fault_triage.theme import Theme, TokenError, get_theme

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TOKENS_PATH = ROOT / "tokens.json"

#: 裸色值：#rgb / #rrggbb / #rrggbbaa（令牌文件本身不算，那是真源）。
HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")

#: 裸字号：形如 font-size: 14px、size=14、"14px"、字号 14 pt。
FONT_SIZE_RE = re.compile(
    r"(?:font[-_ ]?size\s*[:=]\s*['\"]?\d+(?:\.\d+)?(?:px|pt|rem)"
    r"|\bsize\s*=\s*\d+(?:\.\d+)?\b"
    r"|['\"]\d+(?:\.\d+)?px['\"])"
)

#: 允许的裸值（基线 §一）：0、1px、100%。
ALLOWED_BARE = {"0", "1px", "100%"}


def _py_files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def test_tokens_file_exists_and_is_json() -> None:
    assert TOKENS_PATH.is_file(), "项目根必须有 tokens.json 作为令牌真源"
    data = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)


def test_tokens_has_primary_and_semantic_four() -> None:
    """主色与语义四色齐备（基线 §四）。"""
    data = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    color = data["color"]
    assert "primary" in color, "缺主色 color.primary"
    for key in ("success", "danger", "warning", "info"):
        assert key in color, f"缺语义色 color.{key}"
        assert f"on-{key}" in color, f"缺语义色前景 color.on-{key}"


def test_tokens_has_font_ladder_and_semantics() -> None:
    data = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    sizes = data["font"]["size"]
    for key in ("2xs", "xs", "sm", "base", "lg", "xl"):
        assert key in sizes, f"缺字号 font.size.{key}"
    pts = data["font"]["pt"]
    for key in ("2xs", "xs", "sm", "base", "lg", "xl"):
        assert key in pts, f"缺磅值 font.pt.{key}"
    for key in ("success", "danger", "warning", "info"):
        assert key in data["terminal"]["color"], f"缺终端语义色 terminal.color.{key}"
        assert key in data["terminal"]["sgr"], f"缺终端 ANSI 参数 terminal.sgr.{key}"


def test_tokens_motion_registered_but_disabled() -> None:
    """四档时长全部登记，终端形态启用 0 处。"""
    data = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    motion = data["motion"]
    for key in ("dur-1", "dur-2", "dur-3", "dur-4"):
        assert key in motion, f"缺动效档位 motion.{key}"
    assert motion["enabled"] is False, "终端与表格形态动效应为 0 处"
    assert data["meta"]["motion_enabled_count"] == 0


def test_source_has_no_bare_hex_colors() -> None:
    """源码里不出现裸色值。"""
    offenders: list[str] = []
    for path in _py_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#") and not stripped.startswith("#!"):
                continue  # 纯注释行
            for match in HEX_RE.finditer(line):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {stripped}")
    assert not offenders, "源码出现裸色值，应改为从 tokens.json 取：\n" + "\n".join(offenders)


def test_source_has_no_bare_font_sizes() -> None:
    """源码里不出现裸字号。"""
    offenders: list[str] = []
    for path in _py_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#") and not stripped.startswith("#!"):
                continue
            for match in FONT_SIZE_RE.finditer(line):
                value = match.group(0).strip()
                if value in ALLOWED_BARE:
                    continue
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {stripped}")
    assert not offenders, "源码出现裸字号，应改为从 tokens.json 取：\n" + "\n".join(offenders)


def test_theme_reads_all_values_from_tokens() -> None:
    """theme.py 取到的值与 tokens.json 逐项一致。"""
    theme = get_theme()
    data = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    assert theme.source == TOKENS_PATH
    assert theme.color("primary") == data["color"]["primary"]
    assert theme.color("danger") == data["color"]["danger"]
    assert theme.font_size("base") == data["font"]["size"]["base"]
    assert theme.font_pt("base") == data["font"]["pt"]["base"]
    assert theme.font_family("sans") == data["font"]["family"]["sans"]
    assert theme.space("4") == data["space"]["4"]
    assert theme.radius("md") == data["radius"]["md"]
    assert theme.motion("dur-2") == data["motion"]["dur-2"]
    assert theme.terminal_color("accent") == data["terminal"]["color"]["accent"]
    assert theme.terminal_sgr("danger") == data["terminal"]["sgr"]["danger"]


def test_theme_missing_key_raises_readable_error() -> None:
    """缺键报错要写清缺哪个键，不是 KeyError。"""
    theme = get_theme()
    with pytest.raises(TokenError) as excinfo:
        theme.color("no-such-color")
    message = str(excinfo.value)
    assert "color.no-such-color" in message
    assert "primary" in message, "错误信息应列出同层可用的键"


def test_theme_missing_nested_key_raises_readable_error() -> None:
    theme = get_theme()
    with pytest.raises(TokenError) as excinfo:
        theme.font_size("no-such-step")
    assert "font.size.no-such-step" in str(excinfo.value)


def test_theme_check_complete_passes() -> None:
    """自检通过：主色与语义四色（两个表面）齐备。"""
    theme = get_theme()
    theme.check_complete()
    assert set(theme.semantic_colors()) == {"success", "danger", "warning", "info"}


def test_theme_check_complete_reports_missing() -> None:
    """令牌被改坏时自检要指出缺哪几个键。"""
    broken = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    del broken["color"]["danger"]
    theme = Theme(tokens=broken, source=TOKENS_PATH)
    with pytest.raises(TokenError) as excinfo:
        theme.check_complete()
    assert "color.danger" in str(excinfo.value)


def test_theme_missing_file_raises_readable_error(tmp_path: Path) -> None:
    """令牌文件不在时，错误要说清去了哪几个地方。"""
    with pytest.raises(TokenError) as excinfo:
        Theme.load(tmp_path / "nope" / "tokens.json")
    message = str(excinfo.value)
    assert "找不到令牌文件" in message
    assert "FAULT_TRIAGE_TOKENS" in message


def test_theme_env_var_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """环境变量可指向别处的令牌文件（院内部署挂只读目录）。"""
    alt = tmp_path / "alt-tokens.json"
    alt.write_text(TOKENS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("FAULT_TRIAGE_TOKENS", str(alt))
    theme = Theme.load()
    assert theme.source == alt


def test_ansi_sequence_uses_token_sgr() -> None:
    """ANSI 序列的 SGR 参数取自令牌，不写死在代码里。"""
    theme = get_theme()
    sgr = theme.terminal_sgr("danger")
    assert theme.ansi("danger") == f"\x1b[{sgr}m"
    assert theme.ansi_reset == f"\x1b[{theme.terminal_sgr('reset')}m"


def test_pack_theme_maps_tokens_to_openpyxl_styles() -> None:
    """导出表格的样式映射全部落在令牌上。"""
    from openpyxl.styles import PatternFill

    from fault_triage.pack import theme as pack_theme

    tokens = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    header = pack_theme.header_font()
    assert header.size == tokens["font"]["pt"]["sm"]
    assert header.color.rgb.endswith(tokens["color"]["text"].lstrip("#").upper())

    fill = pack_theme.header_fill()
    assert isinstance(fill, PatternFill)
    assert fill.start_color.rgb.endswith(tokens["color"]["surface-muted"].lstrip("#").upper())

    danger = pack_theme.state_fill("pending_writeback")
    assert danger.start_color.rgb.endswith(tokens["color"]["danger"].lstrip("#").upper())
    unknown = pack_theme.state_fill("no-such-state")
    assert unknown.start_color.rgb.endswith(tokens["color"]["surface-muted"].lstrip("#").upper())

    assert pack_theme.number_alignment().horizontal == "right"
    assert pack_theme.mono_font().name == tokens["font"]["family"]["mono"]


def test_pack_theme_column_widths_use_token_bounds() -> None:
    """列宽区间取自令牌，不写死数字。"""
    from fault_triage.pack import theme as pack_theme

    tokens = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    headers = ["group_id", "error_message"]
    rows = [{"group_id": "g1", "error_message": "x" * 500}]
    widths = pack_theme.column_widths(headers, rows)
    assert widths["group_id"] >= tokens["table"]["column-width-min"]
    assert widths["error_message"] <= tokens["table"]["column-width-max"]


def test_design_system_mirror_matches_source() -> None:
    """design-system 里的镜像必须与真源逐字一致，不许各自漂移。"""
    mirror = ROOT / "design-system" / "default" / "tokens.json"
    assert mirror.is_file(), "design-system/default/tokens.json 镜像缺失"
    canonical = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    mirrored = json.loads(mirror.read_text(encoding="utf-8"))
    assert mirrored == canonical, "design-system 镜像与根目录 tokens.json 不一致，改色请改真源后同步镜像"


def test_no_stale_token_css() -> None:
    """生成器的 CSS 副本已随改写删除，避免误当第二真源。"""
    stale = ROOT / "design-system" / "default" / "tokens.css"
    assert not stale.exists(), "design-system/default/tokens.css 仍是改写前的旧色板，应删掉以免误用"
