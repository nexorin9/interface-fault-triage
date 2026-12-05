#!/usr/bin/env python3
"""benchmark CLI：在样例上跑本产品 vs 朴素做法，产出 docs/benchmark.md。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fault_triage.benchmark import render_report, run_benchmark  # noqa: E402
from fault_triage.ingest.file_drop import read_csv_flow_records  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="人工基线 vs 本产品对照")
    parser.add_argument("--input", default=str(ROOT / "tests/samples/esb_flow_sample.csv"))
    parser.add_argument("--out", default=str(ROOT / "docs/benchmark.md"))
    args = parser.parse_args()

    ingest = read_csv_flow_records(Path(args.input))
    report = run_benchmark(list(ingest.records), label=Path(args.input).stem)
    text = render_report([report])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(
        f"{report['rows']} 行耗时 {report['product']['elapsed_seconds']:.4f}s，"
        f"组数 {report['product']['groups']} vs 朴素 {report['naive']['groups']}，"
        f"漏组 {report['diff']['missed_count']} / 误并 {report['diff']['extra_count']}"
    )
    print(f"报告已写入 {out}")


if __name__ == "__main__":
    main()
