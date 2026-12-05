"""任务 51：日志与摘要中不含 token、密码、Authorization 头值。"""

from __future__ import annotations

import json

import pytest

from fault_triage import config
from fault_triage.obs import JsonLogger


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setenv("ESB_TOKEN", "esb-super-secret-token-A1B2")
    monkeypatch.setenv("ITSM_TOKEN", "itsm-super-secret-token-C3D4")
    monkeypatch.setenv("ESB_DB_PASSWORD", "dbpassword-secret-E5F6")
    yield


def test_logger_output_has_no_secret_plaintext(tmp_path):
    log = JsonLogger(tmp_path / "run.log")
    log.info(
        "outbound", "submit",
        header="Authorization: Bearer itsm-super-secret-token-C3D4",
        detail="使用 dbpassword-secret-E5F6 连接",
        token="esb-super-secret-token-A1B2",
    )
    raw = (tmp_path / "run.log").read_text(encoding="utf-8")
    for secret in [
        "esb-super-secret-token-A1B2",
        "itsm-super-secret-token-C3D4",
        "dbpassword-secret-E5F6",
    ]:
        assert secret not in raw
    for line in raw.splitlines():
        json.loads(line)


def test_summary_status_reports_no_secret():
    s = config.status()
    assert all(isinstance(v, bool) for v in s.values())
    blob = json.dumps(s) + json.dumps(config.all_codes() if hasattr(config, "all_codes") else s)
    assert "super-secret" not in blob
