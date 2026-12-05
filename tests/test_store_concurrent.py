"""任务 8：8 进程 × 25 条并发写，共 200 条 0 丢失且逐字相等。"""

from __future__ import annotations

import multiprocessing

import pytest

from fault_triage.models import cache_key_for
from fault_triage.store import SqliteCcrStore

WORKERS = 8
ROWS_PER_WORKER = 25


def _payload(worker_id: int, row_no: int) -> bytes:
    return f"并发行 w={worker_id:02d} i={row_no:03d} 原文逐字校验".encode("utf-8")


def _worker(args: tuple[str, int, int]) -> list[str]:
    """子进程入口：自己开连接写 25 条（模块级函数，fork/spawn 都可导入）。"""
    path, worker_id, count = args
    store = SqliteCcrStore(path)
    try:
        keys: list[str] = []
        for i in range(count):
            keys.append(store.put(_payload(worker_id, i), worker_id * 1000 + i))
        return keys
    finally:
        store.close()


def test_8_processes_x_25_writes_no_loss(tmp_path):
    path = tmp_path / "ccr.sqlite3"
    # 先由父进程建表并开启 WAL，避免子进程同时建表的竞态
    seed = SqliteCcrStore(path)
    seed.close()

    ctx = multiprocessing.get_context("fork")
    with ctx.Pool(WORKERS) as pool:
        batches = pool.map(
            _worker,
            [(str(path), wid, ROWS_PER_WORKER) for wid in range(WORKERS)],
        )

    all_keys = [key for batch in batches for key in batch]
    assert len(all_keys) == WORKERS * ROWS_PER_WORKER == 200
    assert len(set(all_keys)) == 200  # 键唯一，无互相覆盖

    store = SqliteCcrStore(path)
    try:
        assert store.count() == 200
        for wid in range(WORKERS):
            for i in range(ROWS_PER_WORKER):
                payload = _payload(wid, i)
                got = store.get(cache_key_for(payload))
                assert got is not None, f"丢失 w={wid} i={i}"
                assert got.payload == payload
                assert got.source_line_no == wid * 1000 + i
    finally:
        store.close()
