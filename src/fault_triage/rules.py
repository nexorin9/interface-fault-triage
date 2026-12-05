"""规则注册表：规则 → 依据（文件 + 文号 + 条款 + 原文摘录）→ 判定算子。

依据逐条核自 round 根 ``domain/`` 资产层原文（见 ``spec.md`` §3 / ``plan.md`` §7）。
``R3/R4/R5`` 无统一标准，显式标「经验推断」，**不进硬规则集合**。

规则依据变化要写进 progress.txt（依据文件 + 文号 + 条款）。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "Basis",
    "Rule",
    "RULES",
    "RULE_BINDINGS",
    "HARD_RULE_IDS",
    "EMPIRICAL_RULE_IDS",
    "get_rule",
    "basis_for",
    "is_hard",
    "all_bases",
    "binding_for",
]


@dataclass(frozen=True)
class Basis:
    """一条规则的依据：文件 + 文号 + 条款 + 原文摘录。"""

    file: str           # domain/ 资产层路径
    doc_no: str         # 文号（无标准的标「无 / 经验推断」）
    clause: str         # 条款
    excerpt: str        # 原文摘录（核自资产层）


@dataclass(frozen=True)
class Rule:
    """一条规则：算子 + 依据 + 是否硬规则。"""

    rule_id: str
    name: str
    operator: str       # 判定算子说明
    basis: Basis
    kind: str           # "hard" | "empirical"

    @property
    def is_hard(self) -> bool:
        return self.kind == "hard"


_CORE = "domain/corpus/records/core_systems_18"
_FIXED = "domain/corpus/regulation/hosp_fixed_mgmt_no2"
_FLY = "domain/corpus/regulation/flycheck_mgmt_2023"
_REG735 = "domain/corpus/regulation/regulation_735"

RULES: dict[str, Rule] = {
    "R1": Rule(
        "R1", "错误/超时行零丢弃",
        "retain = (status>=400) or (status_kind in {error,timeout}) or (error_code != '')；硬保底先于估算，不接受模型参与",
        Basis(
            _CORE, "国卫医发〔2018〕8号", "十八、信息安全管理制度（二）4 / （二）7",
            "确保实现本机构患者诊疗信息管理全流程的安全性、真实性、连续性、完整性、稳定性、时效性、溯源性；建立患者诊疗信息系统安全事故责任管理、追溯机制",
        ),
        "hard",
    ),
    "R2": Rule(
        "R2", "结算/医保类接口证据必须可追",
        "interface_code ∈ 结算/医保白名单 → 要求 trace_id 非空，否则标证据不足",
        Basis(
            _FIXED, "国家医疗保障局令第2号", "第六条（五）",
            "具有符合医保协议管理要求的医院信息系统技术和接口标准，实现与医保信息系统有效对接，按要求向医保信息系统传送全部就诊人员相关信息",
        ),
        "hard",
    ),
    "R3": Rule(
        "R3", "归并第1层：同 error_code 聚类",
        "error_code 相等 → 同一候选组；经验推断，进待确认清单，不自动成组",
        Basis(
            "domain/（无统一接口错误码标准）", "无 / 经验推断", "spec.md §3 R3",
            "各 ESB/中间件错误码自定，无国家统一标准；同一 error_code 也可能是不同根因",
        ),
        "empirical",
    ),
    "R4": Rule(
        "R4", "归并第2层：模板归一后相等",
        "归一模板串相等 → 同一候选组；跨错误码标 cross_code",
        Basis(
            "domain/（无统一接口错误码标准）", "无 / 经验推断", "spec.md §3 R4",
            "数字/时间戳/UUID/十六进制串 → 占位符后相等；经验推断，进待确认清单",
        ),
        "empirical",
    ),
    "R5": Rule(
        "R5", "归并第3层：模型语义判定",
        "same/different/undecidable；只写归因草稿与候选分组两列，人工确认才成组",
        Basis(
            _CORE, "国卫医发〔2018〕8号（经验推断）", "十八（二）4",
            "真实性、溯源性对归因准确性的要求；语义等价为经验推断，进待确认清单",
        ),
        "empirical",
    ),
    "R6": Rule(
        "R6", "脏行/截断行隔离，零丢弃",
        "解析失败行进 quarantine；恒等 total == kept + offloaded + quarantined",
        Basis(
            _CORE, "国卫医发〔2018〕8号", "十八（二）4",
            "确保实现本机构患者诊疗信息管理全流程的安全性、真实性、连续性、完整性、稳定性、时效性、溯源性",
        ),
        "hard",
    ),
    "R7": Rule(
        "R7", "同批重跑幂等",
        "幂等键 sha256(interface_code|window_start|window_end|group_fp)；命中已开工单不重复 POST",
        Basis(
            _FLY, "国家医疗保障局令第6号", "第十六条",
            "被检查对象应当配合飞行检查工作…及时提供真实、有效、完整的文件、记录、票据、凭证、数据",
        ),
        "hard",
    ),
    "R8": Rule(
        "R8", "导出件脱敏",
        "字段级白名单 + 掩码；出包前二次扫描残留自检",
        Basis(
            _REG735, "国务院令第735号", "第二十四条",
            "加强共享数据使用全过程管理，确保共享数据安全",
        ),
        "hard",
    ),
    "R9": Rule(
        "R9", "前后结论一致才出包",
        "组集合一致率 ≥ 0.90，否则拒绝出包并写失败报告",
        Basis(
            "github_ref/headroom/headroom/evals/__main__.py", "开源对照（非法规）", ":39-41",
            "accuracy_preservation_rate < 0.9 → sys.exit(1)",
        ),
        "hard",
    ),
    "R10": Rule(
        "R10", "落工单前必须人工确认分组",
        "仅 group.state == confirmed 才允许 POST；唯一推进者是人工确认",
        Basis(
            _FIXED, "国家医疗保障局令第2号", "第六条（五）",
            "按要求向医保信息系统传送全部就诊人员相关信息——传送内容须准确完整，不得由程序单方判定",
        ),
        "hard",
    ),
}

#: 规则到判定的绑定（任务 52 S2）：每条硬规则绑定到真正执行它的模块/函数。
#: 绑定是「依据不留作装饰」的可回查证据——测试逐一 import 并断言函数存在。
RULE_BINDINGS: dict[str, tuple[str, str]] = {
    "R1": ("fault_triage.gate", "retain_hard"),
    "R2": ("fault_triage.merge.state", "mark_evidence_insufficient"),
    "R6": ("fault_triage.quarantine", "QuarantinedRow"),
    "R7": ("fault_triage.outbound.itsm", "idempotency_key_for"),
    "R8": ("fault_triage.desensitize", "scan_export_dir"),
    "R10": ("fault_triage.merge.state", "ensure_confirmed"),
}

HARD_RULE_IDS = frozenset(r for r, rule in RULES.items() if rule.kind == "hard")
EMPIRICAL_RULE_IDS = frozenset(r for r, rule in RULES.items() if rule.kind == "empirical")


def get_rule(rule_id: str) -> Rule:
    try:
        return RULES[rule_id]
    except KeyError:
        raise KeyError(f"未登记的规则 {rule_id}；已登记：{', '.join(sorted(RULES))}")


def basis_for(rule_id: str) -> Basis:
    return get_rule(rule_id).basis


def is_hard(rule_id: str) -> bool:
    return get_rule(rule_id).is_hard


def all_bases() -> dict[str, Basis]:
    return {rid: rule.basis for rid, rule in RULES.items()}


def binding_for(rule_id: str) -> tuple[str, str]:
    """返回该规则绑定的 (模块路径, 函数名)。"""
    return RULE_BINDINGS[rule_id]
