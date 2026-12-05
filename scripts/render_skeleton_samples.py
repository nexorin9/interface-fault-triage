#!/usr/bin/env python3
"""渲染视觉骨架样例产物。

把终端七态与取证包正文各渲染一份样例，落到 ``tests/artifacts/``：

- ``terminal-skeleton.txt`` —— 默认 / 加载 / 空 / 错 / 禁用 / 悬停 / 焦点七态；
- ``report-skeleton.md``    —— 取证包正文（五个区块），数据取自真实形态样例。

产物是人眼核对用的：它必须与实时渲染**逐字一致**（渲染是确定性的，不写生成
时刻），测试会拿这一点当断言。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fault_triage.ingest.file_drop import read_csv_flow_records  # noqa: E402
from fault_triage.merge.deterministic import merge_l1  # noqa: E402
from fault_triage.render.report import render_report  # noqa: E402
from fault_triage.render.terminal import TerminalRenderer  # noqa: E402

SAMPLE = ROOT / "tests" / "samples" / "esb_flow_sample.csv"
ARTIFACTS = ROOT / "tests" / "artifacts"


def build_groups():
    """用真实形态样例跑一遍归并，拿到候选根因组与证据行。"""
    ingest = read_csv_flow_records(SAMPLE)
    records = ingest.records
    window_start = min((r.ts for r in records), default="")
    window_end = max((r.ts for r in records), default="")
    groups = merge_l1(records, window_start=window_start, window_end=window_end)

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
            "status_kind": rec.status_kind.value,
            "error_code": rec.error_code,
            "error_message": rec.error_message,
            "raw_sha256": rec.raw_sha256,
            "cache_key": rec.cache_key,
        }
        for rec in records
    ]
    return ingest, groups, evidence_rows, first_message, window_start, window_end


def render_terminal_sample(groups, first_message) -> str:
    """七态样例：每态一段，段头写明这是什么态。"""
    renderer = TerminalRenderer(width=120)
    blocks: list[str] = []
    for state, heading, extra in (
        ("default", "默认态：根因组清单（一组一行 + 右对齐计数 + 取回键）", {}),
        ("loading", "加载态：可覆写的进度行（行首带回车符）", {}),
        ("empty", "空态：本批无异常行", {}),
        ("error", "错态：可分辨错误码 + 原因 + 建议排查顺序", {}),
        ("disabled", "禁用态：未确认分组不给落单入口", {}),
        ("hover", "悬停态：行首 ▸（ASCII 终端降级为 >）", {"index": 0}),
        ("focus", "焦点态：行首 ·（ASCII 终端降级为 |）", {"index": 1}),
    ):
        blocks.append(f"—— {heading} ——")
        if state == "default":
            blocks.append(
                renderer.render_groups(groups, error_messages=first_message, heading="根因组 5 组")
            )
        elif state == "loading":
            blocks.append(renderer.render_progress("读取接口流水", 12, 25).rstrip())
        elif state == "empty":
            blocks.append(renderer.render_empty())
        elif state == "error":
            blocks.append(
                renderer.render_error(
                    "ingest.file_missing",
                    "读不到输入文件：/mnt/esb/2026-11-19/call_log.csv",
                    None,
                )
            )
        elif state == "disabled":
            blocks.append(
                renderer.render_disabled(
                    "落单入口未开放",
                    "分组需人工确认后才能提交工单；未确认不写回、不自动开工单。",
                    len(groups),
                )
            )
        else:
            blocks.append(
                renderer.render_state(
                    state, groups=groups, error_messages=first_message, **extra
                )
            )
        blocks.append("")
    return "\n".join(blocks).rstrip() + "\n"


def main() -> int:
    ingest, groups, evidence_rows, first_message, window_start, window_end = build_groups()
    ARTIFACTS.mkdir(parents=True, exist_ok=True)

    terminal_text = render_terminal_sample(groups, first_message)
    (ARTIFACTS / "terminal-skeleton.txt").write_text(terminal_text, encoding="utf-8")

    report_text = render_report(
        batch_id="esb_flow_sample-a6dfe0c9",
        groups=groups,
        evidence_rows=[row for row in evidence_rows if row["status_kind"] != "ok"],
        window_start=window_start,
        window_end=window_end,
        command="fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/",
        counts={
            "total": ingest.total,
            "kept": sum(1 for r in ingest.records if r.is_fault),
            "offloaded": sum(1 for r in ingest.records if not r.is_fault),
            "quarantined": len(ingest.quarantined),
            "error_rows": sum(1 for r in ingest.records if r.is_fault),
            "error_retention_rate": 1.0,
            "cache_keys": len(ingest.records),
        },
    )
    (ARTIFACTS / "report-skeleton.md").write_text(report_text, encoding="utf-8")

    print(f"终端样例 → {ARTIFACTS / 'terminal-skeleton.txt'}")
    print(f"取证包样例 → {ARTIFACTS / 'report-skeleton.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
