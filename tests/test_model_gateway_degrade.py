"""任务 24：退避重试 ≤2 次、审计留痕、不可达人话降级且不阻塞出包。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup
from fault_triage.merge.state import can_submit
from fault_triage.model_gateway import (
    AUDIT_FIELDS,
    ModelGateway,
    ModelUnreachable,
    mark_unreachable,
)

SCHEMA = {
    "type": "object",
    "required": ["group_id", "verdict", "confidence", "canonical_signature", "rationale"],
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
MESSAGES = [{"role": "user", "content": "判断 G001 是否同一根因"}]


def good_payload():
    result = {
        "group_id": "G001",
        "verdict": "same_root_cause",
        "confidence": 0.9,
        "canonical_signature": "upstream-timeout",
        "rationale": "两处均为上游超时",
    }
    return {
        "id": "chatcmpl-ok",
        "choices": [
            {"message": {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}}
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 5},
    }


def make_group(state=GroupState.MERGED_CANDIDATE):
    return RootCauseGroup(
        group_id="G001",
        interface_code="HIS-001",
        error_code="ETIMEDOUT",
        group_fp="fp-001",
        state=state,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
        evidence_refs=[
            EvidenceRef("t-1", 128, 4096, "sha256:abc", "abc"),
            EvidenceRef("t-2", 129, 4200, "sha256:def", "def"),
        ],
    )


def _start_stub(responder):
    state = {"calls": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            state["calls"].append(body)
            status, payload = responder(len(state["calls"]))
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return state, server, f"http://127.0.0.1:{server.server_address[1]}/v1"


@pytest.fixture
def gateway_env(monkeypatch):
    servers = []

    def start(responder):
        state, server, base_url = _start_stub(responder)
        servers.append(server)
        monkeypatch.setenv("MODEL_BASE_URL", base_url)
        monkeypatch.setenv("MODEL_API_KEY", "test-model-key")
        monkeypatch.setenv("MODEL_NAME", "local-model")
        monkeypatch.setenv("MODEL_TIMEOUT_SECONDS", "5")
        return state

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_500_twice_then_fail_degrades_with_audit(gateway_env, tmp_path):
    state = gateway_env(lambda n: (500, {"error": "server busy"}))
    sleeps = []
    audit = tmp_path / "out" / "B1" / "model_calls.jsonl"
    state_audit = tmp_path / "out" / "B1" / "state_audit.jsonl"
    gateway = ModelGateway(
        max_attempts=3,
        backoff_seconds=0.5,
        sleep_fn=sleeps.append,
        audit_path=audit,
    )
    group = make_group()

    with pytest.raises(ModelUnreachable) as exc:
        gateway.complete_json(MESSAGES, SCHEMA, batch_id="B1")
    gateway.close()

    msg = str(exc.value)
    assert "模型服务不可达，已退回确定性归并" in msg
    assert "Traceback" not in msg
    assert sleeps == [0.5, 1.0]
    assert len(state["calls"]) == 3

    lines = audit.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    for line in lines:
        meta = json.loads(line)
        for key in AUDIT_FIELDS:
            assert key in meta
        assert meta["prompt_sha256"]
        assert meta["verdict"] == "http_500"

    mark_unreachable(group, audit_path=state_audit)
    assert group.state == GroupState.PENDING_MANUAL_MERGE
    assert group.attribution_draft == ""
    assert "归因草稿未生成" in group.rationale
    assert not can_submit(group)
    assert group.state not in (GroupState.CONFIRMED, GroupState.TICKET_OPENED)

    # 主路径仍出包：降级不影响确定性产物的生成。
    pack = tmp_path / "out" / "B1" / "取证包.md"
    pack.write_text("# 取证包\n根因组 G001（待人工归并）\n", encoding="utf-8")
    assert pack.exists()
    assert json.loads(
        state_audit.read_text(encoding="utf-8").splitlines()[-1]
    )["to"] == "pending_manual_merge"


def test_500_twice_then_success_recovers(gateway_env, tmp_path):
    def responder(n):
        if n < 3:
            return 500, {"error": "busy"}
        return 200, good_payload()

    state = gateway_env(responder)
    sleeps = []
    gateway = ModelGateway(
        max_attempts=3, backoff_seconds=0.5, sleep_fn=sleeps.append,
        audit_path=tmp_path / "calls.jsonl",
    )
    data = gateway.complete_json(MESSAGES, SCHEMA)
    gateway.close()
    assert data["verdict"] == "same_root_cause"
    assert len(state["calls"]) == 3
    assert sleeps == [0.5, 1.0]


def test_schema_mismatch_retried_then_degraded(gateway_env, tmp_path):
    bad = good_payload()
    result = json.loads(bad["choices"][0]["message"]["content"])
    result.pop("rationale")
    bad["choices"][0]["message"]["content"] = json.dumps(result)

    gateway_env(lambda n: (200, bad))
    sleeps = []
    audit = tmp_path / "calls.jsonl"
    gateway = ModelGateway(
        max_attempts=3, backoff_seconds=0.5, sleep_fn=sleeps.append, audit_path=audit
    )
    with pytest.raises(ModelUnreachable) as exc:
        gateway.complete_json(MESSAGES, SCHEMA)
    gateway.close()
    assert "schema_mismatch" in str(exc.value)
    assert sleeps == [0.5, 1.0]
    metas = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert [m["verdict"] for m in metas] == ["schema_mismatch"] * 3
