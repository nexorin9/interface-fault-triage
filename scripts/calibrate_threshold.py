"""全局冗余阈值标定：在压力集上扫描阈值，输出保留率与误丢风险。

同一输入两次运行结果完全一致（表内不写时间戳、不引入随机数）；默认阈值
``DEFAULT_BLOAT_THRESHOLD=0.5`` 在标定表中必有对应行。

用法：
    python3 scripts/calibrate_threshold.py --input tests/stress/flow_seed101_120.csv \
        --out reports/threshold-table.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fault_triage.estimators import get_estimator  # noqa: E402
from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD, retain_hard  # noqa: E402
from fault_triage.ingest.file_drop import read_csv_flow_records  # noqa: E402
from fault_triage.routing import route  # noqa: E402

__all__ = [
    "DEFAULT_THRESHOLD",
    "THRESHOLDS",
    "TABLE_COLUMNS",
    "load_records",
    "score_records",
    "calibrate",
    "write_table",
]

#: 默认阈值必须与门控模块的默认值一致，且在标定表中占一行。
DEFAULT_THRESHOLD = DEFAULT_BLOAT_THRESHOLD

#: 固定扫描网格（含默认阈值），保证可复现。
THRESHOLDS: tuple[float, ...] = (
    0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0,
)

TABLE_COLUMNS = ("threshold", "retain_rate", "offload_rate", "false_drop_risk", "sample_count")


def load_records(path: str | Path) -> list[object]:
    """从压力集 CSV 读取 FlowRecord；缺列/截断行由取数层隔离，不在此静默造数。"""
    return list(read_csv_flow_records(path).records)


def _text_of(record: object) -> str:
    return (
        getattr(record, "error_message", "")
        or getattr(record, "raw_text", "")
        or str(record)
    )


def score_records(records: Sequence[object]) -> list[tuple[bool, float]]:
    """逐条路由并估算冗余分，返回 ``(是否硬保底, 冗余分)``。"""
    scored: list[tuple[bool, float]] = []
    for record in records:
        text = _text_of(record)
        decision = route(record, text=text)
        result = get_estimator(decision.chosen_estimator)([record])
        hard, _ = retain_hard(record)
        scored.append((hard, float(result.score)))
    return scored


def calibrate(
    records: Iterable[object], thresholds: Sequence[float] | None = None
) -> list[dict[str, float | int]]:
    """扫描阈值表：保留率 / offload 率 / 误丢风险 / 样本数。"""
    scored = score_records(list(records))
    total = len(scored)
    grid = sorted(set(thresholds if thresholds is not None else THRESHOLDS))
    table: list[dict[str, float | int]] = []
    for threshold in grid:
        offloaded = [score for hard, score in scored if not hard and score >= threshold]
        retain_rate = (total - len(offloaded)) / total if total else 1.0
        offload_rate = len(offloaded) / total if total else 0.0
        # 误丢风险代理量：被 offload 行的冗余分总和 / 样本数（确定性、可复现）
        false_drop_risk = sum(offloaded) / total if total else 0.0
        table.append(
            {
                "threshold": round(float(threshold), 6),
                "retain_rate": round(retain_rate, 6),
                "offload_rate": round(offload_rate, 6),
                "false_drop_risk": round(false_drop_risk, 6),
                "sample_count": total,
            }
        )
    return table


def write_table(rows: Sequence[dict[str, float | int]], path: str | Path) -> Path:
    """把标定表写成 CSV。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=TABLE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return target


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="扫描冗余阈值并输出保留率与误丢风险")
    parser.add_argument(
        "--input",
        default=str(ROOT / "tests" / "stress" / "flow_seed101_120.csv"),
        help="压力集 CSV 路径",
    )
    parser.add_argument(
        "--out",
        default=str(ROOT / "reports" / "threshold-table.csv"),
        help="标定表 CSV 输出路径",
    )
    args = parser.parse_args(argv)

    records = load_records(args.input)
    table = calibrate(records)
    target = write_table(table, args.out)
    print(f"样本 {len(records)} 条，标定表：{target}")
    for row in table:
        print(
            f"threshold={row['threshold']:.2f} "
            f"retain_rate={row['retain_rate']:.3f} "
            f"offload_rate={row['offload_rate']:.3f} "
            f"false_drop_risk={row['false_drop_risk']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
