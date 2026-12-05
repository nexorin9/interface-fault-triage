"""任务 32 S5：GB18030 生僻字 / UTF-8 BOM / latin-1 兜底 / 无效字节进隔离。"""

from __future__ import annotations

import json

from fault_triage.ingest.base import decode_bytes
from fault_triage.ingest.file_drop import read_jsonl_flow_records


def test_gb18030_rare_characters_decode():
    text = "报文含生僻字 𠮷龘齾，编码转换正常"
    data = text.encode("gb18030")
    decoded, enc = decode_bytes(data)
    assert decoded == text and enc == "gb18030"


def test_utf8_bom_is_stripped_and_recorded():
    data = b"\xef\xbb\xbf" + '{"call_time":"2026-11-19T00:12:04Z","interface_code":"X","status":"200"}'.encode("utf-8")
    decoded, enc = decode_bytes(data)
    assert enc == "utf-8-sig"
    assert not decoded.startswith("\ufeff")
    assert json.loads(decoded)["interface_code"] == "X"


def test_latin1_fallback_never_raises():
    data = bytes(range(0x80, 0x100))
    decoded, enc = decode_bytes(data)
    assert enc == "latin-1"
    assert len(decoded) == 128


def test_invalid_bytes_line_goes_to_quarantine(tmp_path):
    """级联兜底后语义仍解不出的行 —— 隔离而非丢弃；解析绝不抛栈。"""
    p = tmp_path / "bad.jsonl"
    good = json.dumps(
        {"call_time": "2026-11-19T00:12:04Z", "interface_code": "X", "status": "200"},
        ensure_ascii=False,
    )
    p.write_bytes(
        (good + "\n" + '{"broken":\xff\xfe' + "\n").encode("latin-1")
    )
    result = read_jsonl_flow_records(p)
    assert len(result.records) == 1
    assert len(result.quarantined) == 1
    assert result.total == len(result.records) + len(result.quarantined)
    assert result.identity_ok
    assert result.quarantined[0].raw_line


def test_decode_bytes_prefers_utf8_when_both_valid():
    text = "调用成功"
    decoded, enc = decode_bytes(text.encode("utf-8"))
    assert (decoded, enc) == (text, "utf-8")
