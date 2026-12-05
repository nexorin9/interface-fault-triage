"""任务 38 S2/S5：整批失败只写 failed-ingest.json，无六件套，退出码非 0。"""

from __future__ import annotations

import json

import pytest

from fault_triage.errors import IngestError
from fault_triage.ingest.base import SIX_PACK_FILES, fail_batch


@pytest.mark.parametrize(
    "code",
    [
        "ingest.connect_failed",
        "ingest.auth_failed",
        "ingest.view_missing",
        "ingest.encoding_error",
        "ingest.timeout",
        "ingest.permission_denied",
    ],
)
def test_fatal_ingest_errors_leave_no_partial_pack(tmp_path, code):
    out = tmp_path / "out"
    report, exit_code = fail_batch(
        out, "batch-fatal", IngestError(code, "现场原因"), source_kind="db_view"
    )
    assert exit_code != 0
    assert report.exists()
    assert report.name == "failed-ingest.json"
    batch_dir = out / "batch-fatal"
    for name in SIX_PACK_FILES:
        assert not (batch_dir / name).exists(), f"整批失败不得产出半成品 {name}"
    # 竖切阶段已有的三件产物同样不得出现
    for name in ("groups.csv", "evidence.csv", "run-summary.json"):
        assert not (batch_dir / name).exists()
    files = sorted(p.name for p in batch_dir.iterdir())
    assert files == ["failed-ingest.json"]


def test_failed_report_records_shape_and_suggestion(tmp_path):
    report, exit_code = fail_batch(
        tmp_path / "out",
        "batch-http",
        IngestError("ingest.auth_failed"),
        source_kind="http_api",
    )
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert exit_code == 1
    assert payload["source_kind"] == "http_api"
    assert payload["result"] == "failed"
    assert payload["stage"] == "ingest"
    assert payload["suggestion"] and payload["investigation_order"]


def test_partial_success_is_not_treated_as_fatal(tmp_path):
    _, exit_code = fail_batch(
        tmp_path / "out", "batch-partial", IngestError("ingest.partial")
    )
    assert exit_code == 0
