"""任务 16 S4：错误 / 超时 / 带错误码行硬保底，冗余分 0 也 100% 保留。"""

from __future__ import annotations

from fault_triage.gate import annotate_gate_reason, decide, retain_hard
from fault_triage.models import FlowRecord, StatusKind, sha256_hex


def make_record(
    line: int,
    *,
    status_kind: StatusKind = StatusKind.OK,
    status_code: int = 200,
    error_code: str = "",
    message: str = "ok",
    interface: str = "HIS-002-住院入参",
) -> FlowRecord:
    raw = f"{line}|{interface}|{status_kind.value}|{error_code}|{message}"
    return FlowRecord(
        ts="2026-10-12T02:14:31Z",
        interface_code=interface,
        direction="OUTBOUND",
        status=status_kind.value.upper(),
        status_kind=status_kind,
        status_code=status_code,
        latency_ms=10,
        raw_status=status_kind.value.upper(),
        raw_latency="10",
        raw_unit="ms",
        error_code=error_code,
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


def test_three_hard_keep_criteria_with_zero_score():
    cases = [
        make_record(1, status_kind=StatusKind.ERROR, message="database down"),
        make_record(2, status_kind=StatusKind.TIMEOUT, message="upstream timeout"),
        make_record(3, status_code=500, error_code="E1001", message="rejected"),
        make_record(4, status_code=400, message="bad request"),
    ]
    for rec in cases:
        hard, hit = retain_hard(rec)
        assert hard is True
        assert hit.startswith("R1:hard_keep:")
        decision = decide(rec, score=0.0)
        assert decision.retain is True
        assert decision.offload is False
        assert decision.gate_reason == hit


def test_1000_rows_with_137_fault_rows_have_full_retention():
    records = []
    for line in range(1, 1001):
        if line <= 137:
            records.append(
                make_record(
                    line,
                    status_kind=StatusKind.ERROR,
                    status_code=500,
                    error_code=f"E{line % 7}",
                    message="fault",
                )
            )
        else:
            records.append(make_record(line, message="ok"))

    kept = [r for r in records if retain_hard(r)[0]]
    assert len(kept) == 137
    assert all(decide(r, score=0.0).retain for r in kept)
    assert sum(1 for r in kept if decide(r, score=1.0).offload) == 0


def test_success_row_without_hard_hit_is_not_force_kept():
    rec = make_record(1, message="ok")
    assert retain_hard(rec) == (False, "")
    assert decide(rec, score=1.0).offload is True


def test_gate_reason_is_annotated_on_record_copy():
    rec = make_record(1, status_kind=StatusKind.TIMEOUT, message="timeout")
    decision = decide(rec, score=0.0)
    annotated = annotate_gate_reason(rec, decision)
    assert annotated.gate_reason.startswith("R1:hard_keep:")
    # 原记录不被修改
    assert not hasattr(rec, "gate_reason")
