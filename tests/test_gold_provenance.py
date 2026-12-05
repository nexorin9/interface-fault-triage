"""任务 6 S5：来源登记、仲裁覆盖与泄漏脚本的出错能力。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLD_DIR = ROOT / "tests" / "gold"
STRESS_DIR = ROOT / "tests" / "stress"
SCRIPT = ROOT / "scripts" / "check_gold_leakage.py"

ALLOWED_SOURCES = {
    "院内已结工单的人工确认分类",
    "人工构造反例",
    "真实脱敏流水片段",
}
ALLOWED_VERDICTS = {"same_root_cause", "different_root_cause", "undecidable"}
DISPUTE_FIELDS = ("case_id", "verdict_a", "verdict_b", "resolution", "rationale", "arbitrator")


def _load_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_annotation_and_disputes_files_present() -> None:
    assert (GOLD_DIR / "ANNOTATION.md").is_file(), "缺少 tests/gold/ANNOTATION.md"
    assert (GOLD_DIR / "disputes.jsonl").is_file(), "缺少 tests/gold/disputes.jsonl"
    assert SCRIPT.is_file(), "缺少 scripts/check_gold_leakage.py"


def test_every_case_has_legal_source_and_annotator() -> None:
    cases = _load_jsonl(GOLD_DIR / "cases.jsonl")
    assert cases
    for case in cases:
        assert case.get("source") in ALLOWED_SOURCES, (
            f"{case['case_id']} 的 source 非法：{case.get('source')!r}"
        )
        annotator = str(case.get("annotator", "")).strip()
        assert annotator.startswith("annotator-") and len(annotator) > len("annotator-"), (
            f"{case['case_id']} 的 annotator 非法：{annotator!r}"
        )


def test_disputes_cover_all_conflicting_cases() -> None:
    cases = _load_jsonl(GOLD_DIR / "cases.jsonl")
    disputes = _load_jsonl(GOLD_DIR / "disputes.jsonl")
    disputed_ids = {c["case_id"] for c in cases if c.get("disputed") is True}
    record_ids = [d["case_id"] for d in disputes]

    assert set(record_ids) == disputed_ids, (
        f"仲裁记录未覆盖全部争议样例：缺 {disputed_ids - set(record_ids)}，"
        f"多 {set(record_ids) - disputed_ids}"
    )
    assert len(record_ids) == len(set(record_ids)), "仲裁记录 case_id 不得重复"

    case_by_id = {c["case_id"]: c for c in cases}
    for record in disputes:
        for field in DISPUTE_FIELDS:
            assert str(record.get(field, "")).strip(), (
                f"{record['case_id']} 的仲裁记录缺 {field}"
            )
        assert record["verdict_a"] in ALLOWED_VERDICTS
        assert record["verdict_b"] in ALLOWED_VERDICTS
        assert record["resolution"] in ALLOWED_VERDICTS
        assert record["resolution"] == case_by_id[record["case_id"]]["expected_verdict"], (
            f"{record['case_id']} 的仲裁结论与金标准 verdict 不一致"
        )
        assert record["arbitrator"].startswith("arbitrator-"), "仲裁人代号非法"


def test_leakage_script_reports_zero_overlap_on_real_dirs() -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--gold", str(GOLD_DIR), "--stress", str(STRESS_DIR)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"泄漏复检失败：{proc.stdout}\n{proc.stderr}"
    assert "case_id 重叠: 0" in proc.stdout
    assert "payload 重叠: 0" in proc.stdout


def test_leakage_script_detects_artificial_id_and_payload_overlap(tmp_path: Path) -> None:
    gold = tmp_path / "gold"
    stress = tmp_path / "stress"
    gold.mkdir()
    stress.mkdir()

    (gold / "cases.jsonl").write_text(
        "\n".join([
            json.dumps({"case_id": "DUP-ID", "input": "人工样例甲"}),
            json.dumps({"case_id": "ONLY-GOLD", "input": "完全相同的载荷"}),
        ]) + "\n",
        encoding="utf-8",
    )
    (stress / "cases.jsonl").write_text(
        "\n".join([
            json.dumps({"case_id": "DUP-ID", "input": "生成器样例乙"}),
            json.dumps({"case_id": "STRESS-ONLY", "input": "完全相同的载荷"}),
        ]) + "\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--gold", str(gold), "--stress", str(stress)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0, "人为制造重叠时脚本必须返回非 0"
    assert "case_id 重叠: 1" in proc.stdout
    assert "payload 重叠: 1" in proc.stdout
    assert "DUP-ID" in proc.stdout and "完全相同的载荷" in proc.stdout
