"""任务 42：根因组表 xlsx 的列头 / 冻结 / 列宽 / 数字右对齐 / 状态色块 / 分片。"""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from fault_triage.models import EvidenceRef, FlowRecord, GroupState, RootCauseGroup, StatusKind
from fault_triage.pack.evidence_pack import GROUP_HEADERS, export_groups_xlsx
from fault_triage.pack.theme import STATE_COLORS, argb
from fault_triage.theme import get_theme


def _record(trace: str, line: int, message: str) -> FlowRecord:
    raw = f"{trace},{message}".encode("utf-8")
    return FlowRecord(
        ts="2026-11-19T01:00:00Z", interface_code="IF-A", direction="OUTBOUND",
        status="500", status_kind=StatusKind.ERROR, status_code=500, latency_ms=12,
        raw_status="500", raw_latency="12", raw_unit="ms", error_code="E1001",
        error_message=message, trace_id=trace, raw_ref="sample.csv",
        raw_sha256=__import__("hashlib").sha256(raw).hexdigest(), source_line_no=line,
        source_byte_offset=line * 10, source_kind="file_drop_csv", adapter="csv",
        raw_text=raw.decode("utf-8"),
    )


def _group(index: int, state: GroupState, interface: str = "IF-A") -> RootCauseGroup:
    return RootCauseGroup(
        group_id=f"G{index:03d}", interface_code=interface, error_code="E1001",
        group_fp=f"fp-{index}", state=state,
        window_start="2026-11-19T00:00:00Z", window_end="2026-11-19T08:00:00Z",
        evidence_refs=[
            EvidenceRef(f"tr-{index}-{j}", index * 10 + j, index * 100 + j,
                        f"sha256:{chr(97 + j) * 64}", chr(97 + j) * 64)
            for j in range(2)
        ],
        idempotency_key=f"key-{index}",
        attribution_draft="疑似同一接口参数校验缺陷",
    )


def test_xlsx_headers_freeze_width_alignment_and_state_colors(tmp_path):
    groups = [
        _group(1, GroupState.CONFIRMED),
        _group(2, GroupState.PENDING_WRITEBACK),
        _group(3, GroupState.VENDOR_ACK),
    ]
    records = [_record("tr-1-0", 10, "连接超时") ]
    path = export_groups_xlsx(groups, tmp_path / "groups.xlsx", records=records)

    assert path.exists()
    wb = load_workbook(path)
    ws = wb["根因组表"]
    assert tuple(cell.value for cell in ws[1]) == GROUP_HEADERS
    assert ws.freeze_panes == "A2"
    assert all(ws.column_dimensions[c].width > 0 for c in "ABCDEFGHI")

    # 数字列右对齐：保留行数（F）/ 原文键数（G）
    header_index = {name: i + 1 for i, name in enumerate(GROUP_HEADERS)}
    for name in ("保留行数", "原文键数"):
        col = header_index[name]
        assert ws.cell(row=2, column=col).alignment.horizontal == "right"
    # 幂等键走等宽字体（theme 的 mono 令牌）
    theme = get_theme()
    assert ws.cell(row=2, column=header_index["幂等键"]).font.name == theme.font_family("mono")

    # 状态色块取值与 tokens.json / pack.theme 映射一致
    for row_index, group in enumerate(groups, start=2):
        cell = ws.cell(row=row_index, column=header_index["状态"])
        fill_key, text_key = STATE_COLORS[group.state.value]
        assert cell.fill.start_color.rgb == argb(theme.color(fill_key))
        assert cell.font.color.rgb == argb(theme.color(text_key))
        assert cell.value == group.state.value


def test_over_200_rows_split_by_interface(tmp_path):
    groups = [_group(i, GroupState.CONFIRMED, "IF-A" if i % 2 else "IF-B") for i in range(1, 211)]
    path = export_groups_xlsx(groups, tmp_path / "groups.xlsx")

    wb = load_workbook(path)
    assert set(wb.sheetnames) == {"IF-A", "IF-B"}
    seen = []
    for ws in wb.worksheets:
        assert ws.freeze_panes == "A2"
        seen.extend(row[0] for row in ws.iter_rows(min_row=2, values_only=True))
    assert len(seen) == 210
    assert sorted(seen) == sorted(g.group_id for g in groups)
