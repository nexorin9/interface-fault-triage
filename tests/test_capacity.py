"""任务 49：容量与分片并行（N 行耗时 M 秒 + 分片/串行一致 + 抽样标注）。"""

from __future__ import annotations

import time

from fault_triage.capacity import (
    SAMPLE_DISCLAIMER,
    iter_flow_records,
    measure_throughput,
    process_sharded,
    sample_records,
)
from fault_triage.models import FlowRecord, StatusKind


def _rec(line):
    return FlowRecord(
        ts="2026-11-19T01:00:00Z", interface_code="HIS-002", direction="INBOUND",
        status="ERROR", status_kind=StatusKind.ERROR, status_code=500,
        latency_ms=10, raw_status="ERROR", raw_latency="10", raw_unit="ms",
        error_code=f"E{line % 50}", error_message=f"boom {line % 7}",
        trace_id=f"T{line}", raw_ref="", raw_sha256=f"h{line}",
        source_line_no=line, source_byte_offset=0, source_kind="test",
        adapter="test", raw_text="x",
    )


def _groups(records):
    # 只读阶段：按 (interface, error_code) 出组指纹；确定性。
    return sorted({f"{r.interface_code}|{r.error_code}" for r in records})


def test_streaming_is_lazy():
    gen = iter_flow_records(_rec(i) for i in range(1000))
    assert next(gen).source_line_no == 0


def test_sharded_parallel_equals_serial():
    records = [_rec(i) for i in range(400)]
    serial = process_sharded(records, _groups, shards=4, parallel=False)
    parallel = process_sharded(records, _groups, shards=4, parallel=True)
    assert serial == parallel


def test_shard_count_does_not_change_conclusion():
    records = [_rec(i) for i in range(200)]
    a = process_sharded(records, _groups, shards=1, parallel=False)
    b = process_sharded(records, _groups, shards=8, parallel=True)
    assert a == b


def test_throughput_reports_n_rows_m_seconds():
    records = [_rec(i) for i in range(5000)]
    result = measure_throughput(records, _groups, shards=4)
    assert result.rows == 5000
    assert result.elapsed_seconds >= 0
    assert "5000 行耗时" in result.summary()
    assert "秒" in result.summary()


def test_sample_ratio_and_disclaimer():
    records = [_rec(i) for i in range(100)]
    sampled = sample_records(records, 0.1)
    assert 0 < len(sampled) < len(records)
    assert SAMPLE_DISCLAIMER == "抽样结果，不作结论"
    assert sample_records(records, 1.0) == records
