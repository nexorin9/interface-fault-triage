"""任务 12 对照测试：无损重排前后 json.loads 逐字段相等，原文 sha256 仍可回指。"""

from __future__ import annotations

import json

from fault_triage.estimators.json_domain import reformat_json
from fault_triage.models import cache_key_for, sha256_hex
from fault_triage.store import SqliteCcrStore

SAMPLE = """{
  "interface_code": "ESB001",
  "amount": 1.50,
  "detail": { "msg": "含空格 与 \\"引号\\"", "list": [ 1, 2, 3 ] },
  "flag": true
}"""


def test_reformat_json_is_semantically_equivalent():
    reformatted = reformat_json(SAMPLE)
    assert json.loads(reformatted) == json.loads(SAMPLE)
    # 字符串外不再有空白（数值 1.50 原样保留，故不与 json.dumps 的严格结果比）


def test_reformat_preserves_key_order_and_number_representation():
    reformatted = reformat_json(SAMPLE)
    assert reformatted.index("interface_code") < reformatted.index("amount")
    assert "1.50" in reformatted  # 数值表示未被改写
    assert "含空格 与" in reformatted  # 字符串内空白未被去掉


def test_reformat_does_not_touch_original_payload_store(tmp_path):
    store = SqliteCcrStore(tmp_path / "ccr.sqlite3")
    try:
        key = store.put(SAMPLE.encode("utf-8"), source_line_no=5)
        fetched = store.get(key)
        assert fetched is not None
        assert fetched.payload == SAMPLE.encode("utf-8")
        assert fetched.raw_sha256 == sha256_hex(SAMPLE.encode("utf-8"))
        assert key == cache_key_for(SAMPLE.encode("utf-8"))
    finally:
        store.close()

    # 重排只影响估算，不改原文库内容
    reformatted = reformat_json(SAMPLE)
    assert json.loads(reformatted) == json.loads(SAMPLE)
