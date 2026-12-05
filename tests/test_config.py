"""任务 4：配置面与凭据安全。"""

from __future__ import annotations

import json

import pytest

from fault_triage import config
from fault_triage.config import CREDENTIALS, ConfigError, redact, status
from fault_triage.obs import JsonLogger
from fault_triage.rules import EMPIRICAL_RULE_IDS, HARD_RULE_IDS, RULES, basis_for


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    yield


def test_env_example_lists_all_credentials_without_values():
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / ".env.example"
    text = p.read_text(encoding="utf-8")
    for name in CREDENTIALS:
        assert name in text
    # 只有变量名与注释，不含真值（形如 KEY=something）
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#") or not line or "=" not in line:
            continue
        key, _, value = line.partition("=")
        assert key.strip() in CREDENTIALS
        rest = value.split("#", 1)[0].strip()
        assert rest == "", f"{key} 不应有真值：{rest!r}"


def test_missing_credential_error_is_readable_and_names_command(monkeypatch):
    monkeypatch.delenv("ESB_TOKEN", raising=False)
    with pytest.raises(ConfigError) as exc:
        config.get("ESB_TOKEN", command="ingest-http")
    msg = str(exc.value)
    assert "ESB_TOKEN" in msg
    assert "ingest-http" in msg
    assert exc.value.missing == ["ESB_TOKEN"]


def test_default_only_for_run_parameter():
    # MODEL_TIMEOUT_SECONDS 有默认值，其它敏感凭据没有
    assert config.get("MODEL_TIMEOUT_SECONDS") == "30"
    with pytest.raises(ConfigError):
        config.get("ITSM_TOKEN")


def test_require_aggregates_missing_names(monkeypatch):
    monkeypatch.delenv("ESB_DB_DSN", raising=False)
    monkeypatch.delenv("ESB_DB_PASSWORD", raising=False)
    with pytest.raises(ConfigError) as exc:
        config.require(["ESB_DB_DSN", "ESB_DB_PASSWORD"], command="db-view")
    assert set(exc.value.missing) == {"ESB_DB_DSN", "ESB_DB_PASSWORD"}


def test_status_reports_only_booleans(monkeypatch):
    monkeypatch.setenv("ESB_TOKEN", "super-secret-token-xyz")
    s = status()
    assert s["ESB_TOKEN"] is True
    assert s["ITSM_TOKEN"] is False
    assert all(isinstance(v, bool) for v in s.values())
    assert "super-secret-token-xyz" not in json.dumps(s)


def test_redact_removes_credential_plaintext(monkeypatch):
    monkeypatch.setenv("ITSM_TOKEN", "itsm-plaintext-12345")
    monkeypatch.setenv("ESB_TOKEN", "esb-plaintext-999")
    text = 'POST with Authorization Bearer itsm-plaintext-12345 and esb-plaintext-999 done'
    safe = redact(text)
    assert "itsm-plaintext-12345" not in safe
    assert "esb-plaintext-999" not in safe
    assert "***REDACTED***" in safe


def test_logger_never_writes_credential_plaintext(monkeypatch, tmp_path):
    monkeypatch.setenv("ESB_TOKEN", "leak-me-token")
    log = JsonLogger(tmp_path / "run.log")
    log.info("ingest", "fetch", token="leak-me-token", detail="Bearer leak-me-token")
    raw = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "leak-me-token" not in raw
    for line in raw.splitlines():
        assert json.loads(line)["stage"] == "ingest"


def test_unknown_credential_raises():
    with pytest.raises(ConfigError):
        config.get("NOT_A_REGISTERED_VAR")


def test_rules_basis_present_and_empirical_separated():
    assert len(RULES) == 10
    for rid, rule in RULES.items():
        basis = rule.basis
        assert basis.file and basis.doc_no and basis.clause and basis.excerpt, rid
        assert basis_for(rid) == basis
    assert {"R3", "R4", "R5"} == set(EMPIRICAL_RULE_IDS)
    assert "R3" not in HARD_RULE_IDS
    assert {"R1", "R2", "R6", "R7", "R8", "R10"} <= set(HARD_RULE_IDS)
