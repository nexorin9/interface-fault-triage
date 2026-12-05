"""任务 31 S5：生成器绝不产出金标准（防自证循环）。"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
GOLD_DIR = ROOT / "tests" / "gold"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fetch_public_samples as fetch  # noqa: E402
import gen_flow_samples as gen  # noqa: E402

GENERATOR_SCRIPTS = (
    SCRIPTS / "gen_flow_samples.py",
    SCRIPTS / "fetch_public_samples.py",
)


def _snapshot(directory: Path) -> dict[str, str]:
    return {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_generator_sources_never_target_gold_directory() -> None:
    for script in GENERATOR_SCRIPTS:
        source = script.read_text(encoding="utf-8")
        assert "tests/gold" not in source, f"{script.name} 中出现了金标准输出路径"
        assert "gold/cases.jsonl" not in source, f"{script.name} 试图写金标准夹具"
        assert "gold/manifest" not in source, f"{script.name} 试图写金标准清单"


def test_default_output_is_not_gold() -> None:
    default = gen.DEFAULT_OUT.resolve()
    assert default != GOLD_DIR.resolve()
    assert GOLD_DIR.resolve() not in default.parents, "默认输出目录不能位于金标准目录内"
    assert default.name == "samples"


def test_generator_refuses_gold_output_path() -> None:
    try:
        gen.generate(seed=1, rows=8, out=GOLD_DIR)
    except ValueError as exc:
        assert "金标准" in str(exc)
    else:
        raise AssertionError("生成器必须拒绝把输出写到金标准目录")


def test_generating_into_temp_does_not_modify_gold(tmp_path: Path) -> None:
    before = _snapshot(GOLD_DIR)
    out = tmp_path / "generated"
    manifest = gen.generate(seed=77, rows=20, out=out)

    assert _snapshot(GOLD_DIR) == before, "运行生成器后金标准目录发生变化"
    for entry in manifest["files"]:
        assert "gold" not in entry["name"].lower()
        assert not (GOLD_DIR / entry["name"]).exists()


def test_fetch_fallback_does_not_modify_gold(tmp_path: Path, monkeypatch) -> None:
    before = _snapshot(GOLD_DIR)

    def boom(url, timeout=None):
        raise OSError("offline")

    monkeypatch.setattr(fetch, "urlopen", boom)
    rc = fetch.main([
        "--url", "https://example.invalid/samples.jsonl",
        "--out", str(tmp_path / "fallback"), "--seed", "3", "--rows", "12",
    ])
    assert rc == 0
    assert _snapshot(GOLD_DIR) == before, "断网降级路径也不得改动金标准目录"
