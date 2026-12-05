"""任务 38 S1/S3/S4：八类取数错误码可分辨；缺列走部分成功、鉴权走整批失败。"""

from __future__ import annotations

import csv
import io
import json

from fault_triage.errors import ERROR_CATALOG, IngestError, all_codes, error_info
from fault_triage.ingest.base import fail_batch, write_failed_ingest_report
from fault_triage.ingest.file_drop import read_csv_flow_records

EIGHT = (
    "ingest.connect_failed",
    "ingest.auth_failed",
    "ingest.view_missing",
    "ingest.missing_column",
    "ingest.encoding_error",
    "ingest.timeout",
    "ingest.partial",
    "ingest.permission_denied",
)


def test_eight_codes_are_distinguishable_with_zh_and_suggestion():
    for code in EIGHT:
        spec = ERROR_CATALOG[code]
        assert spec.code == code
        assert spec.zh and spec.suggestion
        assert isinstance(spec.batch_fatal, bool)
        assert str(IngestError(code)).startswith(f"[{code}]")
    assert set(EIGHT).issubset(all_codes())
    assert error_info("ingest.auth_failed").batch_fatal is True
    assert error_info("ingest.missing_column").batch_fatal is False
    assert len({ERROR_CATALOG[c].zh for c in EIGHT}) == 8  # 八类说明互不重复


def test_missing_column_is_partial_and_keeps_other_columns(tmp_path):
    headers = ["调用时间", "接口编码", "方向", "状态", "耗时", "耗时单位", "错误信息", "链路ID", "原始报文引用", "来源系统"]
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(headers)
    writer.writerow(["2026-11-19T00:12:04Z", "X", "OUTBOUND", "200", "86", "ms", "成功", "t1", "r1", "ESB"])
    p = tmp_path / "no_code.csv"
    p.write_bytes(buf.getvalue().encode("utf-8"))

    result = read_csv_flow_records(p)
    assert "error_code" in result.missing_columns
    assert len(result.records) == 1
    assert result.records[0].status == "200"
    assert result.records[0].error_code == ""
    # 部分成功不触发整批失败退出码
    _, exit_code = fail_batch(tmp_path / "out", "batch-x", IngestError("ingest.missing_column"))
    assert exit_code == 0


def test_auth_failure_is_batch_fatal_and_report_has_investigation(tmp_path):
    report, exit_code = fail_batch(
        tmp_path / "out", "batch-auth", IngestError("ingest.auth_failed", "token 过期")
    )
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert exit_code == 1
    assert payload["code"] == "ingest.auth_failed"
    assert payload["batch_fatal"] is True
    assert payload["reason"] == error_info("ingest.auth_failed").zh
    assert payload["suggestion"]
    assert len(payload["investigation_order"]) >= 2
    assert payload["artifacts"] == []


def test_report_never_contains_credentials(monkeypatch, tmp_path):
    monkeypatch.setenv("ESB_TOKEN", "leak-me-credential")
    report = write_failed_ingest_report(
        tmp_path / "out", "batch-leak", IngestError("ingest.auth_failed", "Bearer leak-me-credential")
    )
    assert "leak-me-credential" not in report.read_text(encoding="utf-8")
