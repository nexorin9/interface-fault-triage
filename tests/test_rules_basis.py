"""任务 52：规则依据与判定的一一对应。"""

from __future__ import annotations

import importlib

import pytest

from fault_triage.rules import (
    EMPIRICAL_RULE_IDS,
    HARD_RULE_IDS,
    RULE_BINDINGS,
    RULES,
    binding_for,
    is_hard,
)


def _resolve(module_path: str, attr: str):
    module = importlib.import_module(module_path)
    return getattr(module, attr)


@pytest.mark.parametrize("rule_id", ["R1", "R2", "R6", "R7", "R8", "R10"])
def test_hard_rule_binding_resolves_to_real_symbol(rule_id):
    module_path, attr = binding_for(rule_id)
    obj = _resolve(module_path, attr)
    assert obj is not None, f"{rule_id} 绑定 {module_path}.{attr} 解析为空"
    assert callable(obj) or isinstance(obj, type), f"{rule_id} 绑定不可执行"


@pytest.mark.parametrize("rule_id", ["R1", "R2", "R6", "R7", "R8", "R10"])
def test_hard_rule_is_marked_hard(rule_id):
    assert rule_id in HARD_RULE_IDS
    assert is_hard(rule_id) is True
    assert RULE_BINDINGS[rule_id] == binding_for(rule_id)


def test_empirical_rules_not_in_hard_set():
    assert set(EMPIRICAL_RULE_IDS) == {"R3", "R4", "R5"}
    for rid in EMPIRICAL_RULE_IDS:
        assert rid not in HARD_RULE_IDS
        assert rid not in RULE_BINDINGS
        assert RULES[rid].kind == "empirical"
        assert "经验推断" in RULES[rid].basis.doc_no or "经验推断" in RULES[rid].basis.excerpt
