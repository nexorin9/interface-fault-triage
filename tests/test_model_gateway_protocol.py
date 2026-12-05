"""任务 23：OpenAI-compatible 协议形态（本地真 HTTP 替身，不联网）。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fault_triage.models import GroupState, RootCauseGroup
from fault_triage.model_gateway import (
    AUDIT_FIELDS,
    ModelGateway,
    ModelProtocolError,
    SchemaValidationError,
    validate_schema,
)

VERDICT_SCHEMA = {
    "type": "object",
    "required": [
        "group_id", "verdict", "confidence", "canonical_signature", "rationale"
    ],
    "properties": {
        "group_id": {"type": "string"},
        "verdict": {
            "type": "string",
            "enum": ["same_root_cause", "different_root_cause", "undecidable"],
        },
        "confidence": {"type": "number"},
        "canonical_signature": {"type": "string"},
        "rationale": {"type": "string"},
    },
}

MESSAGES = [
    {"role": "system", "content": "只输出结构化判定，不输出多余文字"},
    {"role": "user", "content": "判断 G001 的两条错误消息是否同一根因"},
]


def good_payload(verdict="same_root_cause", drop=None):
    result = {
        "group_id": "G001",
        "verdict": verdict,
        "confidence": 0.91,
        "canonical_signature": "upstream-timeout",
        "rationale": "两处报文均指向上游超时",
    }
    if drop:
        result.pop(drop, None)
    return {
        "id": "chatcmpl-stub-01",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps(result, ensure_ascii=False),
                }
            }
        ],
        "usage": {"prompt_tokens": 23, "completion_tokens": 9},
    }


class _StubState:
    def __init__(self, responder):
        self.responder = responder
        self.calls = []


def _start_stub(responder):
    state = _StubState(responder)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            state.calls.append(
                {"path": self.path, "headers": dict(self.headers), "body": body}
            )
            status, payload = state.responder(body, state.calls)
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Request-Id", "req-stub-01")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except Exception:
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return state, server, f"http://127.0.0.1:{server.server_address[1]}/v1"


@pytest.fixture
def gateway_env(monkeypatch):
    servers = []

    def start(responder, *, timeout="5"):
        state, server, base_url = _start_stub(responder)
        servers.append(server)
        monkeypatch.setenv("MODEL_BASE_URL", base_url)
        monkeypatch.setenv("MODEL_API_KEY", "test-model-key")
        monkeypatch.setenv("MODEL_NAME", "local-model")
        monkeypatch.setenv("MODEL_TIMEOUT_SECONDS", timeout)
        return state

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_request_shape_and_response_parse(gateway_env, tmp_path):
    state = gateway_env(lambda body, calls: (200, good_payload()))
    audit = tmp_path / "out" / "B1" / "model_calls.jsonl"
    gateway = ModelGateway(audit_path=audit)
    data = gateway.complete_json(MESSAGES, VERDICT_SCHEMA)
    gateway.close()

    assert data["verdict"] == "same_root_cause"
    call = state.calls[0]
    assert call["path"] == "/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-model-key"
    assert call["body"]["model"] == "local-model"
    assert call["body"]["messages"] == MESSAGES
    assert call["body"]["response_format"] == {"type": "json_object"}

    lines = audit.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    meta = json.loads(lines[0])
    for key in AUDIT_FIELDS:
        assert key in meta
    assert meta["request_id"] == "req-stub-01"
    assert meta["base_url_host"] == "127.0.0.1"
    assert meta["prompt_sha256"]
    assert meta["prompt_tokens"] == 23
    assert meta["completion_tokens"] == 9
    assert meta["verdict"] == "same_root_cause"


def test_schema_missing_field_is_protocol_error_and_never_advances_state(gateway_env, tmp_path):
    state = gateway_env(lambda body, calls: (200, good_payload(drop="rationale")))
    gateway = ModelGateway(max_attempts=1, audit_path=tmp_path / "calls.jsonl")
    group = RootCauseGroup(
        group_id="G001", interface_code="HIS-001", error_code="E1", group_fp="fp",
        state=GroupState.MERGED_CANDIDATE, window_start="", window_end="",
    )
    with pytest.raises(SchemaValidationError) as exc:
        gateway.complete_json(MESSAGES, VERDICT_SCHEMA)
    gateway.close()

    assert "rationale" in str(exc.value)
    assert "缺少必需字段" in str(exc.value)
    assert group.state == GroupState.MERGED_CANDIDATE
    assert len(state.calls) == 1
    meta = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert meta["verdict"] == "schema_mismatch"


def test_schema_type_mismatch_is_protocol_error(gateway_env, tmp_path):
    payload = good_payload()
    result = json.loads(payload["choices"][0]["message"]["content"])
    result["confidence"] = "very high"
    payload["choices"][0]["message"]["content"] = json.dumps(result)
    gateway_env(lambda body, calls: (200, payload))
    gateway = ModelGateway(max_attempts=1, audit_path=tmp_path / "calls.jsonl")
    with pytest.raises(SchemaValidationError) as exc:
        gateway.complete_json(MESSAGES, VERDICT_SCHEMA)
    gateway.close()
    assert "confidence" in str(exc.value)
    assert "类型不符" in str(exc.value)


def test_bad_json_content_is_protocol_error(gateway_env, tmp_path):
    payload = good_payload()
    payload["choices"][0]["message"]["content"] = "not-a-json{missing}"
    gateway_env(lambda body, calls: (200, payload))
    gateway = ModelGateway(max_attempts=1, audit_path=tmp_path / "calls.jsonl")
    with pytest.raises(ModelProtocolError) as exc:
        gateway.complete_json(MESSAGES, VERDICT_SCHEMA)
    gateway.close()
    assert "JSON" in str(exc.value)


def test_dict_content_and_validate_schema_helper(gateway_env, tmp_path):
    payload = good_payload("undecidable")
    payload["choices"][0]["message"]["content"] = json.loads(
        payload["choices"][0]["message"]["content"]
    )
    gateway_env(lambda body, calls: (200, payload))
    gateway = ModelGateway(max_attempts=1, audit_path=tmp_path / "calls.jsonl")
    data = gateway.complete_json(MESSAGES, VERDICT_SCHEMA)
    gateway.close()
    assert data["verdict"] == "undecidable"
    validate_schema(data, VERDICT_SCHEMA)
