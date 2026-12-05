"""原文寻址库（CCR：按取回键取回逐字原文）。

源产品机制：原文按哈希键存在 ``CcrStore`` 里，输出侧只留一个取回标记，
运行期凭标记取回原文——「**线上有损、端到端无损**」（``crates/headroom-core/src/ccr/mod.rs:1-8``）。
``CcrStore`` 只需 put / get 两个方法（``mod.rs:40-47``），``SqliteCcrStore`` 是
生产默认后端且**默认 WAL**（``mod.rs:370-375``）。

本轮把指纹从 blake3 换成 **sha256**：等保审计要求能与 ``sha256sum`` 互验，
且部分国产化环境没有 blake3。行为等价（键稳定、键唯一）由对照测试守住。
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional, Protocol

from .models import cache_key_for, sha256_hex

__all__ = ["CcrStore", "SqliteCcrStore", "StoredPayload", "HashMismatchError"]

#: 并发写等待锁的时长（毫秒）：多进程跑批时 WAL 仍可能短暂 ``database is locked``。
_BUSY_TIMEOUT_MS = 30_000
#: 锁冲突重试次数与退避基数（秒）。
_MAX_RETRIES = 8
_RETRY_BACKOFF = 0.01


class HashMismatchError(RuntimeError):
    """取回时指纹与实际字节不符：拒绝返回脏数据。"""


@dataclass(frozen=True)
class StoredPayload:
    """取回结果：原始字节 + 元信息。"""

    cache_key: str
    raw_sha256: str
    payload: bytes
    source_line_no: int
    created_at: str


class CcrStore(Protocol):
    """原文寻址库协议：put / get 两个方法即可（与源产品一致）。"""

    def put(self, payload: bytes, source_line_no: int = 0) -> str:
        """存入原文，返回取回键。同 payload 必得同键。"""
        ...

    def get(self, cache_key: str) -> Optional[StoredPayload]:
        """按取回键取回逐字原文；不存在返回 ``None``。"""
        ...


class SqliteCcrStore:
    """SQLite 后端（WAL 为生产默认）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), timeout=_BUSY_TIMEOUT_MS / 1000)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ccr_store (
                cache_key      TEXT PRIMARY KEY,
                raw_sha256     TEXT NOT NULL,
                payload        BLOB NOT NULL,
                source_line_no INTEGER NOT NULL DEFAULT 0,
                created_at     TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    # -- CcrStore 协议 ---------------------------------------------------
    def _run_with_retry(self, sql: str, rows: Iterable[tuple]) -> None:
        """在锁冲突时退避重试；WAL 已降低冲突概率，多进程跑批仍需兜底。"""
        last: sqlite3.OperationalError | None = None
        for attempt in range(_MAX_RETRIES):
            try:
                self._conn.executemany(sql, list(rows))
                self._conn.commit()
                return
            except sqlite3.OperationalError as exc:
                last = exc
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                time.sleep(_RETRY_BACKOFF * (2 ** attempt))
        assert last is not None
        raise last

    def put(self, payload: bytes, source_line_no: int = 0) -> str:
        """存入原文并返回取回键。

        同一 payload 重复存入是幂等的（主键冲突即覆盖，键与内容一一对应）。
        """
        key = cache_key_for(payload)
        self.put_many([(payload, source_line_no)])
        return key

    def put_many(self, items: Iterable[tuple[bytes, int]]) -> list[str]:
        """批量写：单事务提交，供容量测试与跑批使用；返回每个条目的取回键。"""
        rows: list[tuple[bytes, int]] = list(items)
        values: list[tuple] = []
        keys: list[str] = []
        now = datetime.now(timezone.utc).isoformat()
        for payload, source_line_no in rows:
            keys.append(cache_key_for(payload))
            values.append(
                (keys[-1], sha256_hex(payload), payload, int(source_line_no), now)
            )
        self._run_with_retry(
            """
            INSERT INTO ccr_store (cache_key, raw_sha256, payload, source_line_no, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                raw_sha256 = excluded.raw_sha256,
                payload = excluded.payload,
                source_line_no = excluded.source_line_no
            """,
            values,
        )
        return keys

    def get(self, cache_key: str) -> Optional[StoredPayload]:
        """按取回键取回逐字原文，并校验指纹。"""
        row = self._conn.execute(
            "SELECT cache_key, raw_sha256, payload, source_line_no, created_at"
            " FROM ccr_store WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        key, digest, payload, line_no, created_at = row
        actual = sha256_hex(bytes(payload))
        if actual != digest:
            raise HashMismatchError(
                f"原文库指纹不符：键 {key} 记录的指纹 {digest}，实际字节指纹 {actual}"
            )
        return StoredPayload(
            cache_key=key,
            raw_sha256=digest,
            payload=bytes(payload),
            source_line_no=int(line_no),
            created_at=created_at,
        )

    # -- 辅助 -------------------------------------------------------------
    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM ccr_store").fetchone()[0])

    def journal_mode(self) -> str:
        return str(self._conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()

    def close(self) -> None:
        self._conn.close()
