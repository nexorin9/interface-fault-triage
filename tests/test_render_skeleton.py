"""视觉骨架与状态打磨的验收。

断言四件事：

1. **终端七态齐备**（默认 / 加载 / 空 / 错 / 禁用 / 悬停 / 焦点）——每态都要能渲染出内容；
2. **空态与错态的文案可见**：空态明说「未生成取证包」并给下一步，错态带可分辨
   错误码与建议排查顺序，禁用态不给落单入口；
3. **渲染输出里没有裸 ANSI 十六进制色值**——颜色一律来自 ``tokens.json`` 的 SGR；
4. **导出表格灰度骨架**：表头冻结、列宽、数值右对齐、指纹列等宽，样式值取自令牌。
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from fault_triage.pack import theme as pack_theme
from fault_triage.render.report import REPORT_BLOCKS, render_report
from fault_triage.render.terminal import (
    TERMINAL_STATES,
    TerminalRenderer,
    display_width,
    supports_unicode,
    truncate_display,
)

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "samples" / "esb_flow_sample.csv"
ARTIFACTS = ROOT / "tests" / "artifacts"
TOKENS = json.loads((ROOT / "tokens.json").read_text(encoding="utf-8"))

#: 裸色值：渲染输出里不该出现（颜色只能以 ANSI SGR 出现）。
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b")

#: 去掉 ANSI 序列，便于按列宽断言。
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(scope="module")
def sample_data():
    """真实形态样例跑一遍归并：候选根因组 + 证据行 + 首条错误消息。"""
    from fault_triage.ingest.file_drop import read_csv_flow_records
    from fault_triage.merge.deterministic import merge_l1

    ingest = read_csv_flow_records(SAMPLE)
    records = ingest.records
    groups = merge_l1(
        records,
        window_start=min((r.ts for r in records), default=""),
        window_end=max((r.ts for r in records), default=""),
    )
    group_of_line: dict[int, str] = {}
    for group in groups:
        for ref in group.evidence_refs:
            group_of_line[ref.log_line] = group.group_id
    first_message: dict[str, str] = {}
    for group in groups:
        if group.evidence_refs:
            line = group.evidence_refs[0].log_line
            record = next((r for r in records if r.source_line_no == line), None)
            if record is not None:
                first_message[group.group_id] = record.error_message
    evidence_rows = [
        {
            "group_id": group_of_line.get(rec.source_line_no, ""),
            "trace_id": rec.trace_id,
            "source_line_no": rec.source_line_no,
            "interface_code": rec.interface_code,
            "status": rec.raw_status,
            "error_code": rec.error_code,
            "error_message": rec.error_message,
            "raw_sha256": rec.raw_sha256,
            "cache_key": rec.cache_key,
        }
        for rec in records
    ]
    return ingest, groups, evidence_rows, first_message


@pytest.fixture()
def renderer() -> TerminalRenderer:
    return TerminalRenderer(width=120)


# --------------------------------------------------------------------------
# 七态齐备
# --------------------------------------------------------------------------
def test_seven_states_registered() -> None:
    assert len(TERMINAL_STATES) == 7
    assert set(TERMINAL_STATES) == {
        "default",
        "loading",
        "empty",
        "error",
        "disabled",
        "hover",
        "focus",
    }


def test_every_state_renders_non_empty(renderer: TerminalRenderer, sample_data) -> None:
    """七态逐个渲染，每态都要有内容——没有「只有默认态」的半成品。"""
    _, groups, _, first_message = sample_data
    for state in TERMINAL_STATES:
        text = renderer.render_state(
            state,
            groups=groups,
            error_messages=first_message,
            index=0,
            label="读取接口流水",
            done=12,
            total=25,
            code="ingest.file_missing",
            message="读不到输入文件",
            action="落单入口未开放",
            reason="分组需人工确认",
        )
        assert text.strip(), f"状态 {state} 渲染出空内容"
        assert "\x1b[" in text, f"状态 {state} 没有任何 ANSI 着色"


def test_default_state_is_one_group_per_line(renderer: TerminalRenderer, sample_data) -> None:
    """默认态：一组一行（标题行 + 每个组一行）。"""
    _, groups, _, first_message = sample_data
    text = renderer.render_groups(groups, error_messages=first_message)
    lines = text.splitlines()
    assert len(lines) == len(groups) + 1
    for group in groups:
        assert sum(1 for line in lines if group.group_id in line) == 1


def test_count_is_right_aligned(renderer: TerminalRenderer, sample_data) -> None:
    """计数小字右对齐：不同组的计数落在同一列（按显示宽度算）。"""
    _, groups, _, first_message = sample_data
    text = renderer.render_groups(groups, error_messages=first_message)
    offsets = []
    for line in text.splitlines()[1:]:
        plain = ANSI_RE.sub("", line)
        marker = plain.index("证据")
        end = marker + len("证据 0 条")
        offsets.append(display_width(plain[:end]))
    assert len(set(offsets)) == 1, f"计数列没对齐：{offsets}"


def test_cache_key_is_visible(renderer: TerminalRenderer, sample_data) -> None:
    """每行末尾跟一个可当场取回的取回键。"""
    _, groups, _, first_message = sample_data
    text = ANSI_RE.sub("", renderer.render_groups(groups, error_messages=first_message))
    assert text.count("sha256:") == len(groups)


# --------------------------------------------------------------------------
# 空态 / 错态 / 禁用态
# --------------------------------------------------------------------------
def test_empty_state_says_no_pack_and_next_step(renderer: TerminalRenderer) -> None:
    """空态：明说没出包，并给下一步动作（不是一句「无数据」）。"""
    text = ANSI_RE.sub("", renderer.render_empty())
    assert "未生成取证包" in text
    assert "接着可以" in text


def test_error_state_shows_code_and_ordered_hints(renderer: TerminalRenderer) -> None:
    """错态：可分辨错误码 + 原因 + 编号的排查顺序。"""
    text = ANSI_RE.sub("", renderer.render_error("ingest.file_missing", "读不到输入文件", None))
    assert "[ingest.file_missing]" in text
    assert "原因：读不到输入文件" in text
    assert "建议排查顺序" in text
    assert "    1. " in text
    assert "    2. " in text
    # 排查顺序来自错误码自带的提示表，不同错误码给不同建议。
    other = ANSI_RE.sub("", renderer.render_error("ingest.timeout", "读取超时", None))
    assert other != text


def test_disabled_state_does_not_offer_submit(renderer: TerminalRenderer) -> None:
    """禁用态：条件不满足时不给入口，只说清还差什么。"""
    text = ANSI_RE.sub("", renderer.render_disabled("落单入口未开放", "分组需人工确认", 5))
    assert "落单入口未开放" in text
    assert "5 个根因组" in text
    assert "人工确认" in text


def test_progress_line_overwrites_same_line(renderer: TerminalRenderer) -> None:
    """加载态：进度行以回车开头，便于原地覆写。"""
    text = renderer.render_progress("读取接口流水", 12, 25)
    assert text.startswith("\r")
    assert "读取接口流水" in text
    assert "12/25" in text
    assert renderer.clear_progress().startswith("\r")


# --------------------------------------------------------------------------
# 悬停 / 焦点：约定符号与 ASCII 降级
# --------------------------------------------------------------------------
def test_hover_and_focus_markers(renderer: TerminalRenderer, sample_data) -> None:
    """悬停 ▸、焦点 ·；不可显示时降级为 > 与 |。"""
    _, groups, _, first_message = sample_data
    hover = ANSI_RE.sub("", renderer.render_state("hover", groups=groups, index=0))
    focus = ANSI_RE.sub("", renderer.render_state("focus", groups=groups, index=1))
    assert hover.splitlines()[1].startswith("▸")
    assert focus.splitlines()[2].startswith("·")

    ascii_renderer = TerminalRenderer(width=120, unicode_ok=False)
    hover_ascii = ANSI_RE.sub("", ascii_renderer.render_state("hover", groups=groups, index=0))
    focus_ascii = ANSI_RE.sub("", ascii_renderer.render_state("focus", groups=groups, index=1))
    assert hover_ascii.splitlines()[1].startswith(">")
    assert focus_ascii.splitlines()[2].startswith("|")


def test_supports_unicode_detects_ascii_stream() -> None:
    """按流的编码实测能不能显示约定符号，不猜终端类型。"""

    class AsciiStream:
        encoding = "ascii"

    class Utf8Stream:
        encoding = "utf-8"

    assert supports_unicode(AsciiStream()) is False
    assert supports_unicode(Utf8Stream()) is True


# --------------------------------------------------------------------------
# 颜色只来自令牌
# --------------------------------------------------------------------------
def test_no_bare_hex_colors_in_rendered_output(renderer: TerminalRenderer, sample_data) -> None:
    """渲染输出里不出现裸色值——颜色只能以 ANSI SGR 出现。"""
    _, groups, _, first_message = sample_data
    texts = [
        renderer.render_groups(groups, error_messages=first_message),
        renderer.render_empty(),
        renderer.render_error("ingest.unreadable", "读不出来", None),
        renderer.render_disabled("落单入口未开放", "分组需人工确认", 3),
        renderer.render_progress("读取接口流水", 1, 10),
        renderer.render_state("hover", groups=groups, index=0),
    ]
    for text in texts:
        assert not HEX_RE.search(text), f"渲染输出里出现裸色值：{HEX_RE.search(text).group(0)}"


def test_ansi_sequences_come_from_tokens(renderer: TerminalRenderer) -> None:
    """ANSI 序列的 SGR 参数取自 tokens.json。"""
    text = renderer.render_error("ingest.unreadable", "读不出来", None)
    danger_sgr = TOKENS["terminal"]["sgr"]["danger"]
    assert f"\x1b[{danger_sgr}m" in text
    assert f"\x1b[{TOKENS['terminal']['sgr']['reset']}m" in text


def test_display_width_counts_cjk_as_two() -> None:
    """中文按两列宽算，截断才不会截出半个字。"""
    assert display_width("abc") == 3
    assert display_width("证据") == 4
    assert truncate_display("证据条数", 5) == "证据…"


# --------------------------------------------------------------------------
# 取证包正文骨架
# --------------------------------------------------------------------------
def test_report_has_five_blocks(sample_data) -> None:
    """取证包正文五个区块齐备。"""
    _, groups, evidence_rows, _ = sample_data
    text = render_report(
        batch_id="esb_flow_sample-a6dfe0c9",
        groups=groups,
        evidence_rows=evidence_rows,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T23:59:59Z",
        command="fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/",
        counts={"total": 25, "kept": 13, "offloaded": 12, "quarantined": 2, "error_rows": 13},
    )
    for block in REPORT_BLOCKS:
        assert block in text, f"取证包正文缺区块：{block}"
    assert "sha256:" in text


def test_report_is_deterministic(sample_data) -> None:
    """同一批输入渲染两次必须逐字相同（前后对拍的前提）。"""
    _, groups, evidence_rows, _ = sample_data
    kwargs = dict(batch_id="b-1", groups=groups, evidence_rows=evidence_rows, counts={"total": 25})
    assert render_report(**kwargs) == render_report(**kwargs)


def test_report_escapes_pipes_in_messages() -> None:
    """错误消息里的竖线不能把表格打散。"""
    text = render_report(
        batch_id="b-2",
        groups=[],
        evidence_rows=[
            {
                "group_id": "G001",
                "source_line_no": 7,
                "trace_id": "t-1",
                "interface_code": "HIS-001",
                "status": "500",
                "error_code": "E1",
                "error_message": "字段 a|b 未闭合",
                "raw_sha256": "deadbeef",
                "cache_key": "sha256:deadbeef",
            }
        ],
        counts={"total": 1},
    )
    for line in text.splitlines():
        if "字段" in line:
            unescaped = re.findall(r"(?<!\\)\|", line)
            assert len(unescaped) == 9, f"竖线没转义，表格被打散：{line}"
            assert "a\\|b" in line, "竖线应转义为 \\|"


# --------------------------------------------------------------------------
# 导出表格灰度骨架
# --------------------------------------------------------------------------
def _skeleton_workbook(tmp_path: Path):
    headers = ["group_id", "interface_code", "error_message", "evidence_count", "raw_sha256", "state"]
    rows = [
        {
            "group_id": "G001",
            "interface_code": "HIS-002",
            "error_message": "数据库连接超时",
            "evidence_count": 4,
            "raw_sha256": "a" * 64,
            "state": "merged_candidate",
        },
        {
            "group_id": "G002",
            "interface_code": "LIS-010",
            "error_message": "回写失败",
            "evidence_count": 2,
            "raw_sha256": "b" * 64,
            "state": "ticket_opened",
        },
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = "根因组"
    pack_theme.apply_skeleton(ws, headers, rows, state_column="state")
    path = tmp_path / "groups.xlsx"
    wb.save(path)
    return path, headers, rows


def test_table_skeleton_freezes_header_and_aligns(tmp_path: Path) -> None:
    """表头冻结、列宽有值、数值右对齐、指纹列等宽。"""
    path, headers, _ = _skeleton_workbook(tmp_path)
    wb = load_workbook(path)
    ws = wb["根因组"]
    assert ws.freeze_panes == "A2"
    assert ws.column_dimensions["A"].width > 0
    count_col = headers.index("evidence_count") + 1
    sha_col = headers.index("raw_sha256") + 1
    assert ws.cell(row=2, column=count_col).alignment.horizontal == "right"
    assert ws.cell(row=2, column=sha_col).font.name == TOKENS["font"]["family"]["mono"]
    assert ws.cell(row=2, column=1).font.name == TOKENS["font"]["family"]["sans"]


def test_table_skeleton_styles_come_from_tokens(tmp_path: Path) -> None:
    """表头底色与状态色块都取自令牌，不写死。"""
    path, headers, _ = _skeleton_workbook(tmp_path)
    wb = load_workbook(path)
    ws = wb["根因组"]
    header_fill = ws.cell(row=1, column=1).fill.start_color.rgb
    assert header_fill.endswith(TOKENS["color"]["surface-muted"].lstrip("#").upper())
    state_col = headers.index("state") + 1
    candidate_fill = ws.cell(row=2, column=state_col).fill.start_color.rgb
    assert candidate_fill.endswith(TOKENS["color"]["info"].lstrip("#").upper())
    opened_fill = ws.cell(row=3, column=state_col).fill.start_color.rgb
    assert opened_fill.endswith(TOKENS["color"]["success"].lstrip("#").upper())


# --------------------------------------------------------------------------
# 样例产物
# --------------------------------------------------------------------------
def test_sample_artifacts_are_rendered_and_stable() -> None:
    """样例产物落 tests/artifacts/，且可重复渲染（两次结果一致）。"""
    script = ROOT / "scripts" / "render_skeleton_samples.py"
    subprocess.run([sys.executable, str(script)], cwd=ROOT, check=True, capture_output=True)

    terminal_file = ARTIFACTS / "terminal-skeleton.txt"
    report_file = ARTIFACTS / "report-skeleton.md"
    assert terminal_file.is_file(), "缺终端骨架样例"
    assert report_file.is_file(), "缺取证包正文样例"

    terminal_text = terminal_file.read_text(encoding="utf-8")
    for heading in ("默认态", "加载态", "空态", "错态", "禁用态", "悬停态", "焦点态"):
        assert heading in terminal_text, f"终端样例缺状态：{heading}"
    assert "sha256:" in terminal_text

    report_text = report_file.read_text(encoding="utf-8")
    for block in REPORT_BLOCKS:
        assert block in report_text, f"取证包样例缺区块：{block}"

    # 再渲染一次，产物必须逐字不变。
    before = (terminal_file.read_bytes(), report_file.read_bytes())
    subprocess.run([sys.executable, str(script)], cwd=ROOT, check=True, capture_output=True)
    after = (terminal_file.read_bytes(), report_file.read_bytes())
    assert before == after, "样例产物不可重复渲染"
