"""任务 52：每条依据含文件路径与文号两要素，文号与条款与资产层一致。"""

from __future__ import annotations

import pytest

from fault_triage.rules import RULES, all_bases


@pytest.mark.parametrize("rule_id", list(RULES))
def test_basis_has_file_and_doc_no(rule_id):
    basis = RULES[rule_id].basis
    assert basis.file.strip(), f"{rule_id} 缺文件路径"
    assert basis.doc_no.strip(), f"{rule_id} 缺文号"
    assert basis.clause.strip(), f"{rule_id} 缺条款"
    assert basis.excerpt.strip(), f"{rule_id} 缺原文摘录"


def test_all_bases_covers_ten_rules():
    bases = all_bases()
    assert set(bases) == {f"R{i}" for i in range(1, 11)}


@pytest.mark.parametrize(
    "rule_id,expect_file_fragment,expect_doc_no",
    [
        ("R1", "core_systems_18", "国卫医发〔2018〕8号"),
        ("R2", "hosp_fixed_mgmt_no2", "国家医疗保障局令第2号"),
        ("R6", "core_systems_18", "国卫医发〔2018〕8号"),
        ("R7", "flycheck_mgmt_2023", "国家医疗保障局令第6号"),
        ("R8", "regulation_735", "国务院令第735号"),
        ("R10", "hosp_fixed_mgmt_no2", "国家医疗保障局令第2号"),
    ],
)
def test_hard_rule_citation_matches_asset(rule_id, expect_file_fragment, expect_doc_no):
    basis = RULES[rule_id].basis
    assert expect_file_fragment in basis.file
    assert expect_doc_no in basis.doc_no
