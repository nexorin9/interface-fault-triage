"""任务 19 S3/S4：四类占位符、边界形态、span_map 可还原原文。"""

from __future__ import annotations

from fault_triage.merge.normalize import PLACEHOLDERS, NormalizedText, normalize


def test_four_placeholder_types_in_single_scan():
    raw = (
        "timeout after 30000ms at 2026-10-12T02:14:31Z "
        "trace=550e8400-e29b-41d4-a716-446655440000 ref=0xDEADBEEF"
    )
    result = normalize(raw)

    assert isinstance(result, NormalizedText)
    assert result.template == (
        "timeout after <NUM>ms at <TS> "
        "trace=<UUID> ref=<HEX>"
    )
    assert {s.placeholder for s in result.span_map} == set(PLACEHOLDERS.values())
    assert len(result.span_map) == 4
    assert result.raw == raw


def test_span_map_restores_raw_text_verbatim():
    raw = "first 42 then 2026/10/12 02:14:31 then DEADBEEF then 1.5e-3"
    result = normalize(raw)

    assert result.restore() == raw
    for span in result.span_map:
        assert result.template[span.start : span.end] == span.placeholder
        assert span.raw in raw
        assert span.start < span.end


def test_boundary_shapes():
    cases = [
        ("retry -3 times", "<NUM>"),
        ("ratio 1.5e-3", "<NUM>"),
        ("ratio 0.5", "<NUM>"),
        ("non-iso 2026/10/12 02:14:31", "<TS>"),
        ("non-iso 12/10/2026", "<TS>"),
        ("upper 550E8400-E29B-41D4-A716-446655440000", "<UUID>"),
        ("bare hex DEADBEEF", "<HEX>"),
        ("prefixed hex 0xff", "<HEX>"),
    ]
    for raw, expected in cases:
        result = normalize(raw)
        assert expected in result.template, (raw, result.template)
        assert result.restore() == raw


def test_business_identifiers_are_not_normalized():
    raw = "HIS-002 GOLD-TR-000001 tr-20261119-0001"
    result = normalize(raw)
    assert result.template == raw
    assert result.span_map == ()


def test_single_scan_does_not_renormalize_placeholders():
    raw = "value <NUM> at <TS> should stay literal"
    result = normalize(raw)
    assert result.template == raw
    assert result.span_map == ()
