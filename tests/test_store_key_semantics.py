"""任务 7 对照测试：键稳定性与唯一性。

对照源产物 ``github_ref/headroom/crates/headroom-core/src/ccr/mod.rs`` 的
``marker_for``：同一份 payload 在两边都得稳定且唯一的键。只比稳定性与唯一性，
不要求算法相同（本轮换 sha256，源用 blake3）。
"""

from __future__ import annotations

from pathlib import Path

from fault_triage.models import cache_key_for, sha256_hex

REF = (
    Path(__file__).resolve().parents[2]
    / "github_ref"
    / "headroom"
    / "crates"
    / "headroom-core"
    / "src"
    / "ccr"
    / "mod.rs"
)


def _reference_marker_for(hash_value: str) -> str:
    """按源仓库 ``marker_for`` 的字面格式复刻（只读源码，不改源码）。"""
    return f"<<ccr:{hash_value}>>"


def test_reference_source_declares_stable_marker_format():
    text = REF.read_text(encoding="utf-8")
    assert 'format!("<<ccr:{hash}>>")' in text
    assert "pub fn marker_for" in text


def test_marker_for_is_stable_and_unique():
    digests = [sha256_hex(f"payload-{i}".encode()) for i in range(20)]
    markers = [_reference_marker_for(d) for d in digests]

    # 稳定性：同 hash 多次调用得同一标记
    for digest, marker in zip(digests, markers):
        assert _reference_marker_for(digest) == marker
    # 唯一性：不同 hash 的标记互不相同
    assert len(set(markers)) == len(digests)


def test_our_cache_key_is_stable_and_unique_like_reference():
    payloads = [f"流水行-{i}-状态=200\n".encode("utf-8") for i in range(64)]
    keys = [cache_key_for(p) for p in payloads]

    # 稳定性
    for payload, key in zip(payloads, keys):
        assert cache_key_for(payload) == key
    # 唯一性
    assert len(set(keys)) == len(payloads)
    # 与 sha256sum 可互验：键的后 64 位就是 sha256 十六进制
    assert all(k == "sha256:" + sha256_hex(p) for k, p in zip(keys, payloads))
