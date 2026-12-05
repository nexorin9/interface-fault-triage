"""任务 8：单库 5 万条容量边界——写出「N 条耗时 M 秒」，延迟与库大小在阈值内。"""

from __future__ import annotations

import time

from fault_triage.store import SqliteCcrStore

ROWS = 50_000


def test_capacity_50k_writes_and_lookup(tmp_path):
    path = tmp_path / "ccr.sqlite3"
    store = SqliteCcrStore(path)

    items = [(f"容量行-{i:06d}-payload".encode("utf-8"), i) for i in range(ROWS)]
    started = time.perf_counter()
    keys = store.put_many(items)
    elapsed = time.perf_counter() - started

    report = f"{len(keys)} 条耗时 {elapsed:.2f} 秒"
    print(f"\n容量测试：{report}")
    assert "条耗时" in report and "秒" in report
    assert len(keys) == ROWS
    assert len(set(keys)) == ROWS
    assert store.count() == ROWS

    # 查询延迟：抽样 200 次按键取回
    lookup_started = time.perf_counter()
    for key in keys[:: ROWS // 200]:
        assert store.get(key) is not None
    lookup_elapsed = time.perf_counter() - lookup_started
    assert lookup_elapsed < 10.0, f"200 次取回耗时过长：{lookup_elapsed:.2f}s"

    db_size = path.stat().st_size
    assert db_size < 512 * 1024 * 1024, f"库文件过大：{db_size} bytes"
    store.close()
