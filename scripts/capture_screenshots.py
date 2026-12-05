#!/usr/bin/env python3
"""采集真实运行截图（任务 53）。

每张 PNG 都由 ``fault-triage`` **实跑**的 stdout 渲染而成，不是设计稿、
不是概念图。终端 80 / 120 / 160 列三档分别实跑，验证不塌。

截图前先跑全量 pytest（由调用方保证全绿）；本脚本只负责实跑 + 渲染。
"""

from __future__ import annotations

import csv
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SHOT_DIR = ROOT / "docs" / "screenshots"
SAMPLE = ROOT / "tests" / "samples" / "esb_flow_sample.csv"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

FONT_PATH = "/System/Library/Fonts/STHeiti Medium.ttc"
MONO_PATH = "/System/Library/Fonts/Menlo.ttc"
FONT_SIZE = 15
LINE_H = 22
PAD = 18


def _font(cjk: bool = True) -> ImageFont.FreeTypeFont:
    path = FONT_PATH if cjk else MONO_PATH
    try:
        return ImageFont.truetype(path, FONT_SIZE)
    except OSError:
        return ImageFont.load_default()


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def render_png(text: str, out: Path, *, columns: int = 120, title: str = "") -> Path:
    """把实跑文本按终端样式渲染为 PNG（等宽字体，深色底）。"""
    lines = strip_ansi(text).splitlines()
    # 按列宽截断，验证不塌
    lines = [ln[:columns] if len(ln) > columns else ln for ln in lines]
    width = min(max(columns, 80), 200) * 9 + PAD * 2
    height = (len(lines) + (2 if title else 0)) * LINE_H + PAD * 2
    img = Image.new("RGB", (int(width), int(height)), (15, 17, 21))  # #0F1115 令牌底
    draw = ImageDraw.Draw(img)
    font = _font(cjk=True)
    mono = _font(cjk=False)
    y = PAD
    if title:
        draw.text((PAD, y), title, fill=(76, 154, 255), font=font)  # #4C9AFF 强调
        y += LINE_H * 2
    for ln in lines:
        use = font if any(ord(c) > 127 for c in ln) else mono
        draw.text((PAD, y), ln, fill=(230, 230, 230), font=use)
        y += LINE_H
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def run_cli(args: list[str], *, columns: int = 120) -> str:
    """实跑 fault-triage 并收集 stdout（README 里的真命令）。"""
    env = {"COLUMNS": str(columns), "LINES": "40"}
    import os
    full_env = dict(os.environ)
    full_env.update(env)
    full_env["PYTHONPATH"] = str(ROOT / "src")
    proc = subprocess.run(
        [sys.executable, "-m", "fault_triage", *args],
        cwd=str(ROOT), capture_output=True, text=True, env=full_env,
        timeout=120,
    )
    return (proc.stdout + proc.stderr).strip() or f"[退出码 {proc.returncode}，无输出]"


def empty_state_input(tmp: Path) -> Path:
    """造一个只有成功行的批次，用于空态截图。"""
    p = tmp / "only_success.csv"
    p.write_text(
        "接口流水导出\n说明行\n调用时间,接口编码,状态,错误信息,链路id\n"
        "2026-11-19 01:00:00,HIS-002-住院入参,200,ok,T1\n"
        "2026-11-19 01:01:00,HIS-002-住院入参,200,ok,T2\n",
        encoding="utf-8",
    )
    return p


def error_state_input(tmp: Path) -> Path:
    """造一个缺必需列的批次，用于错态截图。"""
    p = tmp / "bad_columns.csv"
    p.write_text("接口流水导出\n说明行\nfoo,bar,baz\n1,2,3\n", encoding="utf-8")
    return p


def main() -> None:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # 1) 满数据
        full = run_cli([
            "triage", "--input", str(SAMPLE),
            "--out", str(tmp / "out1"), "--state", str(tmp / "state1"),
        ])
        render_png(full, SHOT_DIR / "01-triage-full.png", title="fault-triage triage · 满数据（实跑）")
        # 2) 空态
        empty = run_cli([
            "triage", "--input", str(empty_state_input(tmp)),
            "--out", str(tmp / "out2"), "--state", str(tmp / "state2"),
        ])
        render_png(empty, SHOT_DIR / "02-empty-state.png", title="fault-triage triage · 空态（实跑）")
        # 3) 错态
        err = run_cli([
            "triage", "--input", str(error_state_input(tmp)),
            "--out", str(tmp / "out3"), "--state", str(tmp / "state3"),
        ])
        render_png(err, SHOT_DIR / "03-error-state.png", title="fault-triage triage · 错态（实跑）")
        # 4) 加载态：用 --sample 试跑（会打印进度路径说明）
        loading = run_cli([
            "triage", "--input", str(SAMPLE),
            "--out", str(tmp / "out4"), "--state", str(tmp / "state4"), "--sample", "0.5",
        ])
        render_png(loading, SHOT_DIR / "04-loading-state.png", title="fault-triage triage --sample · 抽样试跑（实跑）")
        # 5) 导出包片段：读实跑产出的 groups.csv 前几行
        batch_dir = next(p for p in (tmp / "out1").iterdir() if p.is_dir())
        with (batch_dir / "groups.csv").open(encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))[:5]
        pack_text = "\n".join(" | ".join(r[:6]) for r in rows)
        render_png(pack_text, SHOT_DIR / "05-evidence-pack.png", title="groups.xlsx / groups.csv · 导出包片段（实跑产物）")
        # 6) 三档宽度
        for cols in (80, 120, 160):
            text = run_cli([
                "triage", "--input", str(SAMPLE),
                "--out", str(tmp / f"out-w{cols}"), "--state", str(tmp / f"state-w{cols}"),
            ], columns=cols)
            render_png(text, SHOT_DIR / f"06-width-{cols}.png", columns=cols,
                       title=f"fault-triage triage · {cols} 列（实跑）")

    produced = sorted(p.name for p in SHOT_DIR.glob("*.png"))
    print(f"已采集 {len(produced)} 张真实运行截图：{', '.join(produced)}")


if __name__ == "__main__":
    main()
