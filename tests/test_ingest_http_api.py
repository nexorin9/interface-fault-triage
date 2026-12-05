"""任务 36 S5：本地替身验证分页 / errors[] 部分成功 / 401 / 超时。"""

from __future__ import annotations

import json

import pytest
import requests

from fault_triage.errors import IngestError
from fault_triage.ingest.base import TimeWindow
from fault_triage.ingest.http_api import HttpApiAdapter


class FakeResponse:
    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


class FakeSession:
    """requests-mock 风格替身：按顺序返回预设响应，并记录每次请求。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {}), "timeout": timeout})
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _row(trace_id, status="200", latency="86", unit="ms"):
    return {
        "call_time": "2026-11-19T00:12:04Z",
        "interface_code": "HIS-001-门诊挂号",
        "direction": "OUTBOUND",
        "status": status,
        "raw_latency": latency,
        "raw_unit": unit,
        "error_code": "" if status == "200" else "E1",
        "error_message": "调用成功" if status == "200" else "服务不可用",
        "trace_id": trace_id,
        "raw_ref": "raw-" + trace_id,
    }


def test_pagination_by_count_and_total():
    session = FakeSession([
        FakeResponse({"data": [_row("t1")], "total": 3}),
        FakeResponse({"data": [_row("t2")], "total": 3}),
        FakeResponse({"data": [_row("t3")], "total": 3}),
    ])
    adapter = HttpApiAdapter("https://esb.local/", "secret-token", page_size=1, session=session)
    result = adapter.fetch_with_result(TimeWindow(), "HIS-001-门诊挂号")

    assert adapter.last_meta["pages_fetched"] == 3
    assert adapter.last_meta["total_reported"] == 3
    assert adapter.last_meta["records_seen"] == 3
    assert len(result.records) == 3
    assert [r.trace_id for r in result.records] == ["t1", "t2", "t3"]
    first = session.calls[0]
    assert first["url"] == "https://esb.local/api/v1/call-logs"
    assert first["headers"]["Authorization"] == "Bearer secret-token"
    assert first["params"]["interface_code"] == "HIS-001-门诊挂号"
    assert first["params"]["page_size"] == 1
    assert [c["params"]["page"] for c in session.calls] == [1, 2, 3]


def test_errors_array_marks_partial_success():
    session = FakeSession([
        FakeResponse({"data": [_row("t1")], "total": 2, "errors": ["子段 2 查询失败"]}),
        FakeResponse({"data": [_row("t2")], "total": 2}),
    ])
    adapter = HttpApiAdapter("https://esb.local", "tok", page_size=1, session=session)
    result = adapter.fetch_with_result(TimeWindow(), "")
    assert result.partial is True
    assert "子段 2 查询失败" in result.errors
    assert len(result.records) == 2


def test_missing_page_is_not_silently_complete():
    session = FakeSession([
        FakeResponse({"data": [_row("t1")], "total": 3}),
        FakeResponse({"data": [], "total": 3}),
    ])
    adapter = HttpApiAdapter("https://esb.local", "tok", page_size=1, session=session)
    result = adapter.fetch_with_result(TimeWindow(), "")
    assert result.partial is True
    assert any("missing_pages" in e for e in result.errors)
    assert adapter.last_meta["gaps"]


def test_401_and_timeout_are_distinguishable():
    unauthorized = FakeSession([FakeResponse({}, status_code=401) for _ in range(3)])
    with pytest.raises(IngestError) as exc:
        HttpApiAdapter("https://esb.local", "tok", retries=2, session=unauthorized).fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.auth_failed"
    assert len(unauthorized.calls) == 3  # 退避重试 ≤2 次

    timed_out = FakeSession([requests.Timeout("upstream slow") for _ in range(3)])
    with pytest.raises(IngestError) as exc:
        HttpApiAdapter("https://esb.local", "tok", retries=2, session=timed_out).fetch(TimeWindow(), "")
    assert exc.value.code == "ingest.timeout"
    assert len(timed_out.calls) == 3  # 超时退避重试 ≤2 次


def test_credentials_from_environment_and_no_token_leak(monkeypatch):
    monkeypatch.setenv("ESB_BASE_URL", "https://esb.internal")
    monkeypatch.setenv("ESB_TOKEN", "leak-me-token")
    session = FakeSession([FakeResponse({"data": [_row("t1")], "total": 1})])
    result = HttpApiAdapter(session=session).fetch_with_result(TimeWindow(), "")
    assert len(result.records) == 1
    assert session.calls[0]["url"] == "https://esb.internal/api/v1/call-logs"
    assert "leak-me-token" not in json.dumps(result.meta, ensure_ascii=False)
