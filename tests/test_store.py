"""任务 7：原文寻址库建库——sha256 取回键 + SQLite WAL + 同 payload 同键。"""

from __future__ import annotations

import pytest

from fault_triage.models import cache_key_for, sha256_hex
from fault_triage.store import SqliteCcrStore


@pytest.fixture
def store(tmp_path):
    s = SqliteCcrStore(tmp_path / "ccr.sqlite3")
    yield s
    s.close()


def test_same_payload_twice_yields_same_cache_key(store):
    payload = b"2026-01-01 08:00:00 INFO  call_id=abc123 status=200"
    first = store.put(payload, source_line_no=1)
    second = store.put(payload, source_line_no=2)

    assert first == second
    assert first == cache_key_for(payload)
    assert store.count() == 1  # 幂等：同内容不产生第二行


def test_get_returns_exact_bytes_and_metadata(store):
    payload = "原文含中文与换行\n第二行".encode("utf-8")
    key = store.put(payload, source_line_no=42)
    got = store.get(key)

    assert got is not None
    assert got.payload == payload
    assert sha256_hex(got.payload) == sha256_hex(payload) == got.raw_sha256
    assert got.cache_key == key
    assert got.source_line_no == 42
    assert got.created_at


def test_different_payloads_do_not_collide(store):
    keys = [store.put(f"payload-{i}".encode(), i) for i in range(50)]
    assert len(set(keys)) == 50
    assert all(k.startswith("sha256:") for k in keys)


def test_journal_mode_is_wal(store):
    assert store.journal_mode() == "wal"


def test_missing_key_returns_none(store):
    assert store.get("sha256:" + "0" * 64) is None
