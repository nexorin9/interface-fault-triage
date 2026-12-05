"""任务 9 边界：畸形 JSON / 花括号文本 / UTF-8 截断片段不误判进 json 域。"""

from __future__ import annotations

import pytest

from fault_triage.routing import extract_features, route_text

MISJUDGE_CASES = [
    '{"interface_code": "ESB001", "status": 200,}',  # 尾逗号畸形
    '{"a": 1 "b": 2}',                               # 缺逗号
    "{foo: bar, baz: qux}",                          # 非 JSON 的花括号文本
    "接口返回片段 {\ufffd",                           # UTF-8 截断片段（替换字符）
    "报文体开头 { 未闭合",                            # 只有左花括号
    '{"broken": "unterminated}',                     # 字符串未闭合
]


@pytest.mark.parametrize("text", MISJUDGE_CASES)
def test_malformed_json_never_lands_in_json_domain(text):
    features = extract_features(text)
    assert features["json_ok"] is False
    decision = route_text(text, source_line_no=1)
    assert decision.detected_type != "json"
    assert decision.chosen_estimator == decision.detected_type
    assert decision.reason


def test_truncated_utf8_flag_is_exposed():
    features = extract_features("截断字节 \ufffd 后续文本")
    assert features["has_replacement_char"] is True


def test_valid_json_still_lands_in_json_domain():
    decision = route_text('{\n  "a": 1,\n  "b": [1, 2, 3]\n}', source_line_no=2)
    assert decision.detected_type == "json"
