"""任务 45：入库前字段级脱敏——原文库检索不到敏感字段原值。"""

from __future__ import annotations

import hashlib
import json

from fault_triage.desensitize import (
    MASK,
    desensitize_record,
    desensitize_text,
    is_sensitive_key,
    prepare_for_storage,
)
from fault_triage.store import SqliteCcrStore

SAMPLE = {
    "ts": "2026-11-19T01:00:00Z",
    "interface_code": "HIS-003-医保结算",
    "patient_name": "张某某",
    "id_card": "110101199001011234",
    "phone": "13800138000",
    "request_body": '{"patient_name":"李某","id_card":"110101199002022345"}',
    "nested": {"patient_name": "王某某", "keep": "公开信息"},
    "items": [{"phone": "13900139000"}, {"keep": "ok"}],
}


def test_sensitive_fields_recognised():
    for key in ("patient_name", "id_card", "ID_CARD", "手机号", "request_body"):
        assert is_sensitive_key(key)
    assert not is_sensitive_key("interface_code")


def test_desensitize_record_masks_all_sensitive_fields():
    masked = desensitize_record(SAMPLE)

    assert masked["patient_name"] == MASK
    assert masked["id_card"] == MASK
    assert masked["phone"] == MASK
    assert masked["request_body"] == MASK
    assert masked["nested"]["patient_name"] == MASK
    assert masked["nested"]["keep"] == "公开信息"
    assert masked["items"][0]["phone"] == MASK
    assert masked["interface_code"] == SAMPLE["interface_code"]
    # 原值不残留在序列化结果里
    serialised = json.dumps(masked, ensure_ascii=False)
    for secret in ("张某某", "110101199001011234", "13800138000", "李某", "13900139000"):
        assert secret not in serialised


def test_desensitize_text_masks_phone_and_long_digits_but_keeps_sha256():
    key = "sha256:" + "1" * 64
    text = f"调用 {key} 手机 13800138000 身份证 110101199001011234 结束"
    masked = desensitize_text(text)

    assert key in masked  # 取回键不受长数字串规则误伤
    assert "13800138000" not in masked
    assert "110101199001011234" not in masked
    assert MASK in masked


def test_store_holds_only_desensitized_payload(tmp_path):
    store = SqliteCcrStore(tmp_path / "ccr.sqlite3")
    payload = prepare_for_storage(SAMPLE)
    cache_key = store.put(payload.encode("utf-8"), source_line_no=1)

    stored = store.get(cache_key)
    assert stored is not None
    text = stored.payload.decode("utf-8")
    for secret in ("张某某", "110101199001011234", "13800138000", "李某", "13900139000"):
        assert secret not in text
    assert hashlib.sha256(stored.payload).hexdigest() == stored.raw_sha256
    store.close()


def test_prepare_for_storage_accepts_plain_text():
    masked = prepare_for_storage("患者姓名=王某某 手机 13700137000")
    assert "王某某" not in masked and "13700137000" not in masked
