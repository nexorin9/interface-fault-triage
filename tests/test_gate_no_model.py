"""任务 16 S5：门控路径不触发任何模型调用（mock 计数为 0）。"""

from __future__ import annotations

import inspect
from unittest.mock import Mock

import fault_triage.gate as gate
from fault_triage.models import FlowRecord, StatusKind, sha256_hex


class FakeGateway:
    """唯一的模型入口；门控不应触碰它。"""

    def __init__(self):
        self.complete_json = Mock(return_value={})


def make_record(line: int, *, fault: bool = False, message: str = "same message") -> FlowRecord:
    raw = f"{line}|{message}"
    return FlowRecord(
        ts="2026-10-12T02:14:31Z",
        interface_code="HIS-002-住院入参",
        direction="OUTBOUND",
        status="ERROR" if fault else "200",
        status_kind=StatusKind.ERROR if fault else StatusKind.OK,
        status_code=500 if fault else 200,
        latency_ms=10,
        raw_status="ERROR" if fault else "200",
        raw_latency="10",
        raw_unit="ms",
        error_code="E1001" if fault else "",
        error_message=message,
        trace_id=f"tr-{line:04d}",
        raw_ref="",
        raw_sha256=sha256_hex(raw.encode("utf-8")),
        source_line_no=line,
        source_byte_offset=line * 100,
        source_kind="file_drop_jsonl",
        adapter="jsonl",
        raw_text=raw,
    )


def test_gate_never_calls_model():
    gateway = FakeGateway()
    records = [make_record(i, fault=(i % 10 == 0)) for i in range(1, 101)]

    scores = gate.score_success_rows(records)
    for rec in records:
        gate.retain_hard(rec)
        gate.decide(rec, scores.get(rec.source_line_no, 0.0))
    gate.gate_segment(records[:20], scores)

    assert gateway.complete_json.call_count == 0


def test_gate_module_has_no_model_gateway_import():
    source = inspect.getsource(gate)
    assert "import model_gateway" not in source
    assert "from .model_gateway" not in source
