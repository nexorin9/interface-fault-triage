"""任务 15：阈值标定表可复现（同输入两次一致），默认阈值在表中有对应行。"""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path
from types import SimpleNamespace

from fault_triage.gate import DEFAULT_BLOAT_THRESHOLD
from fault_triage.models import StatusKind

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "calibrate_threshold.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("calibrate_threshold", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _records() -> list[SimpleNamespace]:
    items: list[SimpleNamespace] = []
    for i in range(200):
        fault = i % 2 == 1
        text = f"call id={i} status={'failed' if fault else 'ok'}"
        items.append(
            SimpleNamespace(
                cache_key=f"sha256:{i:064x}",
                raw_sha256=f"{i:064x}",
                source_line_no=i + 1,
                interface_code="ESB001",
                status_code=500 if fault else 200,
                status_kind=StatusKind.ERROR if fault else StatusKind.OK,
                error_code="E001" if fault else "",
                error_message=text,
                raw_text=text,
            )
        )
    return items


def test_calibration_is_deterministic_and_contains_default_threshold():
    module = _load_script()
    records = _records()

    first = module.calibrate(records)
    second = module.calibrate(records)
    assert first == second

    thresholds = [row["threshold"] for row in first]
    assert DEFAULT_BLOAT_THRESHOLD in thresholds
    assert module.DEFAULT_THRESHOLD == DEFAULT_BLOAT_THRESHOLD
    assert len(thresholds) == len(module.THRESHOLDS)

    # 阈值越高，保留率单调不降（误丢越少）
    rates = [row["retain_rate"] for row in first]
    assert all(low <= high for low, high in zip(rates, rates[1:]))
    assert all(row["sample_count"] == 200 for row in first)


def test_written_table_has_one_row_per_threshold(tmp_path):
    module = _load_script()
    rows = module.calibrate(_records())
    target = module.write_table(rows, tmp_path / "threshold-table.csv")

    with target.open(newline="", encoding="utf-8") as handle:
        parsed = list(csv.DictReader(handle))
    assert len(parsed) == len(rows)
    assert tuple(parsed[0].keys()) == module.TABLE_COLUMNS
    assert any(float(row["threshold"]) == DEFAULT_BLOAT_THRESHOLD for row in parsed)


def test_real_stress_set_calibration_is_reproducible():
    module = _load_script()
    stress = Path(__file__).resolve().parents[1] / "tests" / "stress" / "flow_seed101_120.csv"
    records = module.load_records(stress)
    assert len(records) > 0
    assert module.calibrate(records) == module.calibrate(records)
