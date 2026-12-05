"""任务 40：8 线程并发同键只发一次（锁 + 台账二次检查）。"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from fault_triage.models import EvidenceRef, GroupState, RootCauseGroup
from fault_triage.outbound.itsm import ItSMClient

RECEIPT = {"incident_no": "INC-CONC-001", "state": "created", "accepted_at": "2026-11-19T08:10:00Z"}


@pytest.fixture
def server():
    state: dict[str, Any] = {"calls": 0, "lock": threading.Lock()}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            with state["lock"]:
                state["calls"] += 1
            payload = json.dumps(RECEIPT, ensure_ascii=False)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload.encode())))
            self.end_headers()
            self.wfile.write(payload.encode())

        def log_message(self, *args: Any) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def _group() -> RootCauseGroup:
    return RootCauseGroup(
        group_id="G-CONC",
        interface_code="HIS-002-住院入参",
        error_code="E1001",
        group_fp="fp-concurrent",
        state=GroupState.CONFIRMED,
        window_start="2026-11-19T00:00:00Z",
        window_end="2026-11-19T08:00:00Z",
        evidence_refs=[EvidenceRef("tr-c", 5, 100, "sha256:" + "c" * 64, "c" * 64)],
    )


def test_eight_threads_same_key_send_single_post(server, tmp_path):
    state, base = server
    client = ItSMClient(
        base_url=base, token="t", ledger_path=tmp_path / "idem.json",
        audit_path=tmp_path / "audit.jsonl", max_retries=0,
    )
    barrier = threading.Barrier(8)

    def worker(_: int):
        group = _group()  # 每组对象不同，但幂等键完全相同
        barrier.wait()
        return client.submit_group(group)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(8)))

    assert state["calls"] == 1  # 替身只收到 1 次 POST
    assert all(result.ok for result in results)
    assert sum(1 for result in results if result.skipped) == 7
    assert {result.incident_no for result in results} == {RECEIPT["incident_no"]}

    audit_rows = [
        json.loads(line) for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sum(1 for row in audit_rows if row["action"] == "outbound_submit") == 1
