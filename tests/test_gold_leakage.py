"""任务 5 S5：金标准与压力集双重不重叠，且金标准不是归并/生成器产物。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLD_DIR = ROOT / "tests" / "gold"
STRESS_DIR = ROOT / "tests" / "stress"
SCRIPT = ROOT / "scripts" / "check_gold_leakage.py"

# 生成器与归并代码的特征串：金标准 input 中一个都不能出现。
GENERATOR_MARKERS = ("STRESS-S", "GENFLOW", "tr-synth-", "seed=", "SYN-IF-")
MERGE_OUTPUT_MARKERS = ("规则 R3", "merged_candidate", "group_fp", "经验推断", "G001")


def _load_script_module():
    spec = importlib.util.spec_from_file_location("check_gold_leakage", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _gold_cases() -> list[dict]:
    return [
        json.loads(line)
        for line in (GOLD_DIR / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_directories_physically_isolated() -> None:
    assert GOLD_DIR.is_dir(), "缺少 tests/gold/"
    assert STRESS_DIR.is_dir(), "缺少 tests/stress/"
    assert GOLD_DIR.resolve() != STRESS_DIR.resolve(), "gold 与 stress 不得指向同一目录"
    assert not GOLD_DIR.is_symlink() and not STRESS_DIR.is_symlink(), (
        "gold 与 stress 必须是物理隔离的真实目录"
    )
    assert GOLD_DIR.resolve().parent == STRESS_DIR.resolve().parent == (ROOT / "tests").resolve()


def test_no_case_id_or_payload_overlap() -> None:
    mod = _load_script_module()
    result = mod.compare(GOLD_DIR, STRESS_DIR)
    assert result["id_overlap"] == [], f"case_id 重叠：{result['id_overlap']}"
    assert result["payload_overlap"] == [], f"payload 重叠：{result['payload_overlap']}"
    assert result["gold_count"] > 0 and result["stress_count"] > 0


def test_gold_inputs_not_from_generator_or_merge_engine() -> None:
    """金标准必须人工构造：input 不含生成器模板标记，也不含归并代码产物特征。"""
    for case in _gold_cases():
        text = case["input"]
        for marker in GENERATOR_MARKERS + MERGE_OUTPUT_MARKERS:
            assert marker not in text, (
                f"{case['case_id']} 的 input 含非人工标记 {marker!r}，疑似由生成器/归并代码产出"
            )
        assert case["case_id"].startswith(("POS-", "NEG-")), (
            f"{case['case_id']} 不是人工编号体系"
        )
        assert not case["case_id"].startswith("STRESS-S"), "金标准不得复用压力集编号"


def test_stress_inputs_carry_generator_markers() -> None:
    """反向确认：压力集确实来自生成器，与人工金标准形态不同。"""
    mod = _load_script_module()
    stress = mod.collect(STRESS_DIR)
    assert stress, "压力集为空"
    generated = [item for item in stress if item["case_id"].startswith("STRESS-S")]
    assert len(generated) >= 100, "压力集应包含生成器产出的样例"
    assert any("GENFLOW" in item["payload"] for item in generated), (
        "压力集缺少生成器表头标记，无法与人工金标准区分"
    )
