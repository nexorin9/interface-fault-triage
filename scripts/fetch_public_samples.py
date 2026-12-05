#!/usr/bin/env python3
"""公开 ESB / 网关日志样例拉取，断网时回落本地合成。

优先尝试 ``--url``（或环境变量 ``ESB_PUBLIC_SAMPLE_URL``）指定的公开样例源；
连接失败、响应不合法或未配置地址时**不失败**，写日志后调用
``gen_flow_samples.generate`` 做本地合成，退出码仍为 0。

本脚本只写样例目录与压力目录，绝不写金标准目录。

用法::

    python3 scripts/fetch_public_samples.py --url <公开样例地址> --out tests/samples
    python3 scripts/fetch_public_samples.py --out tests/stress --rows 500 --seed 3
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from gen_flow_samples import DEFAULT_OUT, generate

ROOT = Path(__file__).resolve().parent.parent


def fetch_text(url: str, timeout: float = 2.0) -> bytes:
    """从公开源读取原始字节；网络异常由调用方捕获降级。"""
    with urlopen(url, timeout=timeout) as response:  # noqa: S310 - URL 由调用方显式提供
        return response.read()


def _log(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{stamp} {message}\n"
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(line)
    print(message)


def _validate_and_store(data: bytes, out_dir: Path, seed: int) -> Path | None:
    """校验公开源返回的是逐行 JSON 样例，合法则落盘并返回路径。"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            return None
        rows.append(json.dumps(obj, ensure_ascii=False, sort_keys=True))
    if not rows:
        return None
    target = out_dir / f"public_sample_seed{seed}.jsonl"
    target.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="公开样例优先，断网回落本地合成")
    parser.add_argument("--url", default=os.environ.get("ESB_PUBLIC_SAMPLE_URL", ""),
                        help="公开样例地址；不填则直接走本地合成")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    parser.add_argument("--rows", type=int, default=120, help="回落合成的数据行数")
    parser.add_argument("--seed", type=int, default=7, help="回落合成的随机种子")
    parser.add_argument("--timeout", type=float, default=2.0, help="网络超时秒数")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "fetch_public_samples.log"

    if args.url:
        try:
            data = fetch_text(args.url, timeout=args.timeout)
            target = _validate_and_store(data, out_dir, args.seed)
            if target is None:
                raise ValueError("公开样例内容不是合法的逐行 JSON")
            _log(log_path, f"公开样例获取成功：{target.name}（{target.stat().st_size} bytes）")
            return 0
        except Exception as exc:  # 断网 / 超时 / 内容不合法一律降级，不抛栈
            _log(log_path, f"网络不可用或公开样例不可用：{type(exc).__name__}: {exc}；回落本地合成")
    else:
        _log(log_path, "未配置公开样例地址（--url / ESB_PUBLIC_SAMPLE_URL）；回落本地合成")

    manifest: dict[str, Any] = generate(args.seed, args.rows, out_dir)
    _log(log_path, (
        f"本地合成完成：seed={manifest['seed']}, rows={manifest['rows']}, "
        f"files={','.join(e['name'] for e in manifest['files'])}"
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
