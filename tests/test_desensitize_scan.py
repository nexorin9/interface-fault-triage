"""任务 45：出包前残留自检——命中即报错、列文件与行号、不产半成品包。"""

from __future__ import annotations

import pytest

from fault_triage.desensitize import (
    ResidualSensitiveError,
    assert_clean_export_dir,
    scan_export_dir,
    scan_text,
)
from fault_triage.pack.evidence_pack import export_evidence_pack


def test_scan_text_reports_file_line_and_pattern():
    text = "正常行\n患者姓名：李某某\n联系电话 13800138000\n"
    findings = scan_text(text, file="取证包.md")

    assert findings
    assert any(f.line_no == 2 and "敏感字段" in f.pattern for f in findings)
    assert any(f.line_no == 3 and "手机号" in f.pattern for f in findings)
    assert all("李某某" not in f.snippet and "13800138000" not in f.snippet for f in findings)


def test_scan_export_dir_lists_files_and_lines(tmp_path):
    (tmp_path / "clean.csv").write_text("组号,trace_id\nG001,tr-1\n", encoding="utf-8")
    (tmp_path / "dirty.md").write_text(
        "第一行正常\n第二行 patient_name=张某某\n第三行 13800138000\n", encoding="utf-8"
    )

    findings = scan_export_dir(tmp_path)
    assert findings
    assert {f.file for f in findings} == {"dirty.md"}
    assert {f.line_no for f in findings} == {2, 3}

    with pytest.raises(ResidualSensitiveError) as exc:
        assert_clean_export_dir(tmp_path)
    assert "dirty.md" in str(exc.value)
    assert len(exc.value.findings) == len(findings)


def test_clean_directory_passes(tmp_path):
    (tmp_path / "groups.xlsx").write_bytes(b"\x00\x01binary")
    (tmp_path / "evidence.csv").write_text("组号,trace_id\nG001,tr-1\n", encoding="utf-8")
    assert_clean_export_dir(tmp_path)  # 不抛即通过


def test_export_is_blocked_by_planted_sensitive_file(tmp_path):
    batch_dir = tmp_path / "out" / "B-BLOCK"
    batch_dir.mkdir(parents=True)
    (batch_dir / "leak.md").write_text("patient_name=张某某\n", encoding="utf-8")

    with pytest.raises(ResidualSensitiveError):
        export_evidence_pack(batch_dir, batch_id="B-BLOCK", groups=[])

    # 不产六件套：目标目录只有人为放入的敏感文件，暂存目录已清理。
    assert not (batch_dir / "groups.xlsx").exists()
    assert not (batch_dir / "evidence.csv").exists()
    assert not (batch_dir / "取证包.md").exists()
    assert not (batch_dir / "manifest.json").exists()
    assert list(batch_dir.glob(".staging-*")) == []
