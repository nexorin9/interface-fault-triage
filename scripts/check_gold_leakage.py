#!/usr/bin/env python3
"""金标准泄漏复检：比对 gold 与 stress 的 case_id 与输入 payload。

重叠非空时退出码非 0（失败不静默改数据）。

用法::

    python3 scripts/check_gold_leakage.py
    python3 scripts/check_gold_leakage.py --gold tests/gold --stress tests/stress
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GOLD = ROOT / "tests" / "gold"
DEFAULT_STRESS = ROOT / "tests" / "stress"


def _records(path: Path) -> Iterable[dict]:
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            yield obj


def collect(directory: Path) -> list[dict[str, str]]:
    """收集目录下所有 JSONL 样例的 case_id 与 payload（只取案例文件，跳过 manifest）。"""
    if not directory.is_dir():
        return []
    items: list[dict[str, str]] = []
    for path in sorted(directory.rglob("*.jsonl")):
        for obj in _records(path):
            case_id = obj.get("case_id", "")
            payload = obj.get("input", obj.get("payload", obj.get("raw_text", "")))
            if case_id or payload:
                items.append({"case_id": str(case_id), "payload": str(payload), "file": str(path)})
    return items


def compare(gold_dir: Path, stress_dir: Path) -> dict[str, list[str]]:
    gold = collect(gold_dir)
    stress = collect(stress_dir)

    gold_ids = {item["case_id"] for item in gold}
    stress_ids = {item["case_id"] for item in stress}
    # 空 payload（例如 blank 脏行、仲裁记录无 input）不构成内容重叠。
    gold_payloads = {item["payload"] for item in gold if item["payload"].strip()}
    stress_payloads = {item["payload"] for item in stress if item["payload"].strip()}

    id_overlap = sorted(gold_ids & stress_ids)
    payload_overlap = sorted(gold_payloads & stress_payloads)
    return {
        "gold_count": len(gold),
        "stress_count": len(stress),
        "id_overlap": id_overlap,
        "payload_overlap": payload_overlap,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="金标准与压力集双重不重叠检查")
    parser.add_argument("--gold", default=str(DEFAULT_GOLD), help="金标准目录")
    parser.add_argument("--stress", default=str(DEFAULT_STRESS), help="压力集目录")
    args = parser.parse_args(argv)

    result = compare(Path(args.gold), Path(args.stress))
    print(f"gold 样例数: {result['gold_count']}")
    print(f"stress 样例数: {result['stress_count']}")
    print(f"case_id 重叠: {len(result['id_overlap'])}")
    print(f"payload 重叠: {len(result['payload_overlap'])}")
    overlaps = result["id_overlap"] + result["payload_overlap"]
    if overlaps:
        print("重叠清单:")
        for item in overlaps:
            print(f"  - {item[:160]}")
        return 1
    print("重叠清单: []")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
