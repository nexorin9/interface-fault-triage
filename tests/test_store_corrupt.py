"""任务 8：人为篡改 payload 字节后 get 报哈希不符且不返回内容。"""

from __future__ import annotations

import sqlite3

import pytest

from fault_triage.store import HashMismatchError, SqliteCcrStore


def test_tampered_payload_is_rejected(tmp_path):
    path = tmp_path / "ccr.sqlite3"
    store = SqliteCcrStore(path)
    key = store.put("原始逐字原文-不可篡改".encode("utf-8"), source_line_no=3)

    # 模拟磁盘位翻转/人为篡改：只改 payload 字节，留着原指纹
    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE ccr_store SET payload = ? WHERE cache_key = ?",
        ("被篡改的字节".encode("utf-8"), key),
    )
    conn.commit()
    conn.close()

    with pytest.raises(HashMismatchError) as exc:
        store.get(key)
    assert "指纹不符" in str(exc.value)
    # 异常路径没有返回任何内容（pytest.raises 内无返回即为证）
    store.close()


def test_tampered_raw_sha256_is_also_rejected(tmp_path):
    path = tmp_path / "ccr.sqlite3"
    store = SqliteCcrStore(path)
    key = store.put(b"payload")

    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE ccr_store SET raw_sha256 = ? WHERE cache_key = ?",
        ("0" * 64, key),
    )
    conn.commit()
    conn.close()

    with pytest.raises(HashMismatchError):
        store.get(key)
    store.close()
