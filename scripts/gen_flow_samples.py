#!/usr/bin/env python3
"""合成 ESB 调用流水：jsonl / csv / xlsx 三格式，带种子可复现。

本脚本只写输出目录（默认 ``tests/samples/``，也可指定 ``tests/stress/``），
**绝不写金标准目录**——金标准必须人工标注，否则构成自证循环。

刻意保留的现场脏形态：

- 多表头：前两行说明性文字，第三行才是列名；
- GB18030 生僻字：𠮷 龘 齾；
- 字段缺失、额外列、空行、末行截断；
- 秒 / 毫秒混用；
- 引号内换行的多行错误描述。

用法::

    python3 scripts/gen_flow_samples.py --rows 200 --seed 7 --out tests/stress
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "tests" / "samples"
GOLD_DIR = ROOT / "tests" / "gold"

# 生成器专属标记。金标准中不得出现这些标记（泄漏复检据此判定）。
GENERATOR_MARKERS = ("STRESS-S", "GENFLOW", "tr-synth-", "seed=", "SYN-IF-")

RARE_CHARS = "𠮷龘齾"
BASE_TIME = datetime(2026, 10, 1, 0, 0, 0, tzinfo=timezone.utc)

COLUMNS = [
    "case_id", "调用时间", "接口编码", "方向", "状态", "耗时", "耗时单位",
    "错误码", "错误信息", "链路ID", "原始报文引用", "来源系统",
]

SUCCESS_MESSAGES = ("调用成功", "应答正常", "处理完成")
FAULT_MESSAGES = (
    "结算网关响应超时，等待上游回包超过阈值",
    "数据库连接池耗尽，无法获取空闲连接",
    "医保结算证书校验未通过",
    "回传报文缺少必需的患者标识字段",
    "下游报告服务返回服务不可用",
    "报文含生僻字 " + RARE_CHARS + "，编码转换出现替换符",
)

INTERFACES = (
    "SYN-IF-001-门诊挂号", "SYN-IF-002-住院入参", "SYN-IF-003-医保结算",
    "SYN-IF-004-报告推送", "SYN-IF-005-检验回传",
)
STATUSES = ("OK", "200", "ERROR", "TIMEOUT", "500")
STATUSES_OK = ("OK", "200")
STATUSES_FAULT = ("ERROR", "TIMEOUT", "500")
ERROR_CODES = ("SE-1001", "SE-2002", "SE-3300", "SE-5001")


def _csv_line(values: list[Any]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="")
    writer.writerow(values)
    return buf.getvalue()


def _header_records(seed: int) -> list[dict[str, Any]]:
    lines = [
        f"GENFLOW 合成流水导出,随机种子 seed={seed},,,,,,,,,,",
        "生成说明：本文件由 scripts/gen_flow_samples.py 产出，仅供压力与容量测试,,,,,,,,,,",
    ]
    return [
        {
            "case_id": f"STRESS-S{seed}-H{n:04d}",
            "input": line,
            "row_kind": "header",
            "dirty": "",
        }
        for n, line in enumerate(lines, start=1)
    ]


def _data_records(seed: int, rows: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    for idx in range(1, rows + 1):
        ts = (BASE_TIME + timedelta(seconds=idx * 37)).strftime("%Y-%m-%dT%H:%M:%SZ")
        interface = INTERFACES[rng.randrange(len(INTERFACES))]
        is_fault = idx % 3 == 0
        status = STATUSES_FAULT[rng.randrange(len(STATUSES_FAULT))] if is_fault else STATUSES_OK[rng.randrange(len(STATUSES_OK))]
        error_code = ERROR_CODES[rng.randrange(len(ERROR_CODES))] if is_fault else ""
        if is_fault:
            message = FAULT_MESSAGES[rng.randrange(len(FAULT_MESSAGES))] + f"（序号 {idx}）"
        else:
            message = SUCCESS_MESSAGES[rng.randrange(len(SUCCESS_MESSAGES))]

        if idx == 7 or (is_fault and idx % 5 == 0):
            raw_latency = f"{rng.uniform(0.4, 3.5):.1f}"
            unit = "s"
        else:
            raw_latency = str(rng.randrange(40, 900))
            unit = "ms"

        trace_id = f"tr-synth-{seed}-{idx:06d}"
        raw_ref = f"raw-synth-{idx:06d}"
        values = [
            f"STRESS-S{seed}-{idx:06d}", ts, interface, "OUTBOUND", status,
            raw_latency, unit, error_code, message, trace_id, raw_ref,
            "GENFLOW-GW-01",
        ]
        line = _csv_line(values)
        dirty = ""

        if idx == 2:
            line += ",额外列（列数多于表头）"
            dirty = "extra_column"
        elif idx == 3:
            line = _csv_line(values[:7])
            dirty = "missing_columns"
        elif idx == 4:
            dirty = "rare_chars"
        elif idx == 5:
            message = (
                "推送失败：下游报告服务返回 503\n"
                "详细：报告编号 R-" + str(seed) + "-" + f"{idx:04d}" + " 已被占用"
            )
            line = _csv_line(values[:8] + [message] + values[9:])
            dirty = "multiline"
        elif idx == 6:
            line = ""
            dirty = "blank"
        elif idx == rows and rows >= 8:
            line = line[: max(1, len(line) // 2)]
            dirty = "truncated"

        record = {
            "case_id": f"STRESS-S{seed}-{idx:06d}",
            "input": line,
            "call_time": ts,
            "interface_code": interface,
            "direction": "OUTBOUND",
            "status": status,
            "raw_latency": raw_latency,
            "raw_unit": unit,
            "error_code": error_code,
            "error_message": message,
            "trace_id": trace_id,
            "raw_ref": raw_ref,
            "source_system": "GENFLOW-GW-01",
            "row_kind": "data",
            "dirty": dirty,
        }
        records.append(record)
    return records


def _records(seed: int, rows: int) -> list[dict[str, Any]]:
    return _header_records(seed) + _data_records(seed, rows)


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _jsonl_bytes(records: list[dict[str, Any]]) -> bytes:
    lines = [
        json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for r in records
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _csv_bytes(records: list[dict[str, Any]]) -> bytes:
    notes = [r["input"] for r in records if r["row_kind"] == "header"]
    data = [r["input"] for r in records if r["row_kind"] == "data"]
    lines = notes + [_csv_line(COLUMNS)] + data
    return ("\n".join(lines) + "\n").encode("gb18030")


def _deterministic_xlsx_bytes(records: list[dict[str, Any]]) -> bytes:
    """openpyxl 的 zip 时间戳与文档属性默认取当前时间，这里固定下来保证同种子同字节。"""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "合成流水"
    wb.properties.creator = "gen_flow_samples"
    wb.properties.created = datetime(2020, 1, 1, 0, 0, 0)
    wb.properties.modified = datetime(2020, 1, 1, 0, 0, 0)

    header_notes = _header_records(0)
    ws.append([header_notes[0]["input"]])
    ws.append([header_notes[1]["input"]])
    ws.append(COLUMNS)
    for r in records:
        if r["row_kind"] != "data":
            continue
        ws.append([
            r["case_id"], r["call_time"], r["interface_code"], r["direction"],
            r["status"], r["raw_latency"], r["raw_unit"], r["error_code"],
            r["error_message"], r["trace_id"], r["raw_ref"], r["source_system"],
        ])

    buffer = io.BytesIO()
    wb.save(buffer)
    raw = buffer.getvalue()

    src = zipfile.ZipFile(io.BytesIO(raw), "r")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for info in src.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = info.external_attr
            zf.writestr(fixed, src.read(info.filename))
    src.close()
    return out.getvalue()


def generate(seed: int, rows: int, out: Path | str) -> dict[str, Any]:
    """按种子与规模生成三格式流水，并返回写出的 manifest。"""
    if rows < 8:
        raise ValueError("--rows 至少为 8（需要覆盖全部脏形态）")
    out_dir = Path(out)
    resolved = out_dir.resolve()
    if resolved == GOLD_DIR.resolve() or GOLD_DIR.resolve() in resolved.parents:
        raise ValueError("输出目录不得位于金标准目录内：金标准必须人工标注")
    out_dir.mkdir(parents=True, exist_ok=True)
    records = _records(seed, rows)

    payloads: dict[str, bytes] = {
        f"flow_seed{seed}_{rows}.jsonl": _jsonl_bytes(records),
        f"flow_seed{seed}_{rows}.csv": _csv_bytes(records),
        f"flow_seed{seed}_{rows}.xlsx": _deterministic_xlsx_bytes(records),
    }

    files = []
    for name, payload in payloads.items():
        (out_dir / name).write_bytes(payload)
        suffix = name.rsplit(".", 1)[-1]
        files.append({
            "name": name,
            "format": suffix,
            "seed": seed,
            "rows": rows,
            "data_rows": rows,
            "logical_lines": len(records),
            "physical_lines": payload.count(b"\n"),
            "bytes": len(payload),
            "sha256": _sha256(payload),
        })

    manifest = {
        "generator": "scripts/gen_flow_samples.py",
        "seed": seed,
        "rows": rows,
        "note": "本清单由合成生成器产出；金标准必须人工标注，不得由本脚本生成。",
        "dirty_shapes": [
            "多表头：前两行说明性文字，第三行是列名",
            "GB18030 生僻字 𠮷 龘 齾",
            "字段缺失、额外列、空行、末行截断",
            "秒 / 毫秒混用",
            "引号内换行的多行错误描述",
        ],
        "files": files,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按种子生成可复现的 ESB 流水样例")
    parser.add_argument("--rows", type=int, default=200, help="数据行数（不含表头）")
    parser.add_argument("--seed", type=int, default=7, help="随机种子")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    args = parser.parse_args(argv)

    manifest = generate(args.seed, args.rows, Path(args.out))
    print(f"已生成 {len(manifest['files'])} 个文件到 {args.out}（seed={args.seed}, rows={args.rows}）")
    for entry in manifest["files"]:
        print(f"  {entry['name']}: {entry['bytes']} bytes, sha256={entry['sha256'][:16]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
