"""任务 11 边界：桶内 1 条 / 2 条互异 / 一半重复一半唯一的中间情形。"""

from __future__ import annotations

from fault_triage.estimators import get_estimator

estimate_log = get_estimator("log")


def _row(message: str, interface: str = "ESB001") -> dict:
    return {"interface_code": interface, "status_code": 200, "error_message": message}


def test_single_row_is_never_redundant():
    result = estimate_log([_row("唯一一条成功行")])
    assert result.score == 0.0
    assert result.detail["bucket_size"] == 1


def test_two_distinct_rows_are_low_redundancy():
    result = estimate_log([_row("第一种成功报文"), _row("第二种成功报文")])
    assert 0.0 <= result.score < 0.3
    assert result.detail["unique_ratio"] == 1.0


def test_half_duplicate_half_unique_is_middle_range():
    rows = [_row(f"重复模板 id={i}") for i in range(50)]
    # 用互异汉字构造真正唯一的模板（数字会被归一，故不能用 i 拼在文本里）
    rows += [
        _row("".join(chr(0x4E00 + 200 + i * 3 + j) for j in range(3)))
        for i in range(50)
    ]
    result = estimate_log(rows)
    assert 0.2 <= result.score <= 0.8
    assert result.detail["bucket_count"] == 1
    assert result.detail["unique_ratio"] > 0.4
