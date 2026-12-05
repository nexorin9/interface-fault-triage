"""任务 9：五类报文各走各的估算器；混合报文按优先级落到 json；决定可回查。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fault_triage.models import sha256_hex
from fault_triage.routing import DOMAIN_TYPES, classify, extract_features, route, route_text


def _record(text: str, line: int = 1, interface: str = "ESB001") -> SimpleNamespace:
    return SimpleNamespace(
        cache_key="sha256:" + sha256_hex(text.encode("utf-8")),
        raw_sha256=sha256_hex(text.encode("utf-8")),
        source_line_no=line,
        interface_code=interface,
        status_code=200,
        error_message=text,
        raw_text=text,
    )


SAMPLES = {
    "json": '{"interface_code":"ESB001","status":200,"detail":{"code":0,"msg":"ok"}}',
    "field": "interface_code=ESB001 status=200 latency=12ms mode=sync trace_id=abc123",
    "diff": "--- a/payload.json\n+++ b/payload.json\n@@ -1,3 +1,3 @@\n-\"timeout\": 1000\n+\"timeout\": 3000",
    "log": "2026-01-01 08:00:00 INFO interface=ESB001 call finished ok",
    "prose": "结算服务返回超时，请稍后重试或者联系厂商确认",
}


@pytest.mark.parametrize("expected", DOMAIN_TYPES)
def test_each_domain_routes_to_its_own_estimator(expected):
    text = SAMPLES[expected]
    decision = route(_record(text, line=7), text=text)
    assert decision.detected_type == expected
    assert decision.chosen_estimator == expected
    assert decision.reason.strip()
    assert decision.source_line_no == 7
    assert decision.record_id.startswith("sha256:")
    assert decision.raw_sha256 == sha256_hex(text.encode("utf-8"))


def test_priority_json_beats_other_residual_features():
    # JSON 文本里同时含字段键与 diff 符号，仍应落 json 域
    mixed = '{"interface_code":"ESB001","status":200,"diff":"+a -b","log":"INFO ok"}'
    detected, features, reason = classify(mixed)
    assert detected == "json"
    assert features["json_ok"] is True
    assert reason

    decision = route_text(mixed, source_line_no=3)
    assert decision.detected_type == "json"
    assert decision.chosen_estimator == "json"


def test_features_are_explainable():
    features = extract_features(SAMPLES["diff"])
    assert features["has_hunk_header"] is True
    assert features["has_file_headers"] is True
    assert features["diff_lines"] >= 2

    features = extract_features(SAMPLES["log"])
    assert features["log_prefix_lines"] >= 1


def test_route_text_shortcut_keeps_reason():
    decision = route_text("自由文本报错", source_line_no=12)
    assert decision.detected_type == "prose"
    assert decision.reason
    assert decision.source_line_no == 12
