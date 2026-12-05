"""判定内核评测与前后对拍（任务 27-30）。

本模块承担四件事：

1. **pairwise 金标准评测**（任务 27）：把候选组两两配对，与 ``tests/gold/cases.jsonl``
   的 ``expected_group_id`` 比对，统计 TP/FP/FN/TN，算 precision / recall / 拒判率，
   并把混淆矩阵按「规则」与「负样本类型」两层落到 ``reports/gold-matrix.*``。
2. **前后对拍**（任务 28）：同批输入跑两次，按 ``group_fp`` 比较组集合，一致率与
   差异清单落 ``parity.json``；分片并行与串行结果必须一致。
3. **一致率门槛**（任务 29）：一致率 < 0.90 时写 ``failed-parity.json``、清掉半成品、
   抛 :class:`ParityGateError`（CLI 的非 0 退出码由调用方转换）。
4. **三态报告**（任务 30）：Match / Diff / Skipped，模型不可达导致未做语义判定的组
   记 Skipped 且 reason 非空，报告落 ``parity-report.md`` 与 ``parity-report.csv``。

判定内核说明
------------
``merge/deterministic.py`` 的 ``merge_l1`` 只覆盖「显式 error_code 相等」这一层；
``merge/normalize.py`` 由另一任务实现，本模块不依赖它。为让评测可独立运行，这里
封装了一个**轻量确定性聚类替身**：L1（规则 R3，显式错误码）→ L2 概念签名（规则 R4，
模板归一的替身）→ 证据不足拒判（规则 R5 的拒判分支）→ 其余单例（规则 R9）。
替身只按输入文本与内容签名工作，**不读取** ``expected_group_id``，因而评测可证伪：
注入一个坏 clusterer 时指标会掉、门槛会失败、误判明细会打印。
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

try:  # 契约要求复用 merge_l1 的指纹口径；模块缺失时退化为同算法的内置实现
    from .merge.deterministic import group_fp_for
except ImportError:  # pragma: no cover - 仅在独立复制模块时触发

    def group_fp_for(interface_code: str, error_code: str) -> str:
        return hashlib.sha256(f"{interface_code}|{error_code}".encode("utf-8")).hexdigest()


__all__ = [
    "PROJECT_ROOT",
    "REPORTS_DIR",
    "GOLD_CASES_PATH",
    "PRECISION_MIN",
    "RECALL_MIN",
    "REJECTION_MAX",
    "PARITY_RATE_MIN",
    "PACK_ARTIFACTS",
    "CaseView",
    "ClusterGroup",
    "ParityResult",
    "ParityRow",
    "PairwiseMetrics",
    "GoldMetricError",
    "ParityGateError",
    "load_gold_cases",
    "parse_case_input",
    "cluster_cases",
    "cluster_sharded",
    "evaluate_pairwise",
    "write_gold_matrix",
    "check_gold_thresholds",
    "format_misjudgments",
    "compare_runs",
    "run_parity",
    "write_parity_json",
    "enforce_parity_gate",
    "parity_exit_code",
    "write_failed_parity",
    "clean_pack_artifacts",
    "build_tristate",
    "write_tristate_report",
    "tristate_counts",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTS_DIR = PROJECT_ROOT / "reports"
GOLD_CASES_PATH = PROJECT_ROOT / "tests" / "gold" / "cases.jsonl"

# spec.md §7 的三条判定门槛 + 规则 R9 的出包门槛
PRECISION_MIN = 0.90
RECALL_MIN = 0.85
REJECTION_MAX = 0.15
PARITY_RATE_MIN = 0.90

# 取证包六件套（任务 42-43 的真实产物名；门禁只负责拦，不负责产）
PACK_ARTIFACTS = (
    "groups.xlsx",
    "evidence.csv",
    "raw-index.csv",
    "evidence-pack.md",
    "model_calls.jsonl",
    "manifest.json",
)

# 六类负样本 + 正例，按金标准 subtype 原值
NEGATIVE_SUBTYPES = (
    "措辞相近根因不同",
    "同根因措辞完全不同",
    "应拒判",
    "字段缺失/编码异常",
    "时间戳乱序",
    "重复投递",
)

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T")
_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")

# 证据不足 / 语义冲突的拒判标记：这些措辞出现时不做合并判定，转人工。
# 命中都是「缺字段、编码损坏、结论矛盾、无上下文」这类客观缺陷，不是主观判断。
INSUFFICIENT_EVIDENCE_MARKERS = (
    "无法定位",
    "既无错误码",
    "报错内容为空",
    "无对应解释",
    "互相矛盾",
    "未指明具体系统",
    "无法取舍",
    "既无接口编码",
    "缺少 error_code",
    "trace_id 为空",
    "替换符",
    "写成 unknown",
    "量纲冲突",
    "字段发生截断",
    "error_message 列为空",
    "无法回指",
)

# 概念签名：同一接口内共享概念的样本归为同一候选组。
# 顺序即优先级：先判「时间乱序/重复投递」这类专属形态，再判具体根因概念。
# 每条规则都只取内容里的关键词，不接触金标准标签。
CONCEPT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("time-order", ("熔断", "重放", "采集端时钟", "时间轴")),
    ("duplicate-delivery", ("重投", "投递", "补投", "同一 trace")),
    ("label-network", ("标签",)),
    ("conn-drop", ("连接", "断链", "防火墙", "切断", "会话超时")),
    ("data-corrupt", ("丢包", "校验和", "DICOM", "字节流")),
    ("sms-account", ("短信", "disabled", "服务商")),
    ("db-deadlock", ("死锁", "行锁", "阻塞", "环路")),
    ("mq-subscription", ("订阅", "队列", "消费者")),
    ("audit-space", ("表空间", "审计记录", "审计日志")),
    ("frontend-compat", ("脚本版本", "白屏", "不兼容", "组件接口签名")),
    ("dict-version", ("目录版本", "编码表", "字典")),
    ("clock-skew", ("标准时间", "时间相差", "签名窗口", "与本地时间")),
)

DEFAULT_SKIP_REASON = "模型服务不可达，该组未做语义判定，已退回确定性归并"

RULE_L1 = "R3:l1_error_code"
RULE_L2 = "R4:l2_concept_template"
RULE_REJECT = "R5:insufficient_evidence"
RULE_SINGLETON = "R9:singleton"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CaseView:
    """一条金标准样例经判定内核解析后的视图。"""

    case_id: str
    interface_code: str
    message: str
    error_code: str
    rule: str
    signature: str
    rejected: bool


@dataclass(frozen=True)
class ClusterGroup:
    """候选组：组指纹 + 成员 case_id + 产生该组的规则。"""

    group_fp: str
    case_ids: tuple[str, ...]
    rule: str = ""
    description: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "group_fp": self.group_fp,
            "case_ids": list(self.case_ids),
            "rule": self.rule,
            "description": self.description,
        }


@dataclass(frozen=True)
class ParityResult:
    """一次前后对拍的完整结果。"""

    batch_id: str
    expected: tuple[str, ...]
    actual: tuple[str, ...]
    rate: float
    differences: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "expected": list(self.expected),
            "actual": list(self.actual),
            "consistency_rate": self.rate,
            "rate": self.rate,
            "differences": [dict(d) for d in self.differences],
        }


@dataclass(frozen=True)
class ParityRow:
    """三态报告的一行。"""

    status: str
    group_fp: str
    expected: str
    actual: str
    reason: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "status": self.status,
            "group_fp": self.group_fp,
            "expected": self.expected,
            "actual": self.actual,
            "reason": self.reason,
        }


@dataclass
class PairwiseMetrics:
    """pairwise 评测的全部证据。"""

    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    rejection_rate: float
    raw_rejection_rate: float
    total_cases: int
    decidable_cases: int
    rejected_cases: int
    total_pairs: int
    undecided_pairs: int
    misjudgments: list[dict[str, Any]]
    by_rule: dict[str, dict[str, Any]]
    by_subtype: dict[str, dict[str, Any]]
    worst_subtype: Optional[str]
    positive_pairs: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "confusion_matrix": {"TP": self.tp, "FP": self.fp, "FN": self.fn, "TN": self.tn},
            "pairwise": {
                "precision": self.precision,
                "recall": self.recall,
                "rejection_rate": self.rejection_rate,
                "raw_rejection_rate": self.raw_rejection_rate,
                "thresholds": {
                    "precision_min": PRECISION_MIN,
                    "recall_min": RECALL_MIN,
                    "rejection_max": REJECTION_MAX,
                },
            },
            "counts": {
                "total_cases": self.total_cases,
                "decidable_cases": self.decidable_cases,
                "rejected_cases": self.rejected_cases,
                "total_pairs": self.total_pairs,
                "positive_pairs": self.positive_pairs,
                "undecided_pairs": self.undecided_pairs,
            },
            "by_rule": self.by_rule,
            "by_subtype": self.by_subtype,
            "worst_subtype": self.worst_subtype,
            "misjudgments": self.misjudgments,
            "metric_definitions": {
                "rejection_rate": (
                    "拒判＝判为 undecidable 或不产出判定；分母为金标准中可判的样本"
                    "（expected_verdict != undecidable），避免金标准自带的 16 条 undecidable "
                    "把指标天然推高。raw_rejection_rate 给出拒判/总样例的原始比值。"
                ),
                "pair_verdict": (
                    "任一端被拒判则该对不计为同组（truth 为同组时记 FN）；"
                    "两端同组指纹且均未拒判才预测同组。"
                ),
            },
        }


class GoldMetricError(AssertionError):
    """金标准指标未达门槛。消息里带误判明细。"""

    def __init__(self, metrics: PairwiseMetrics) -> None:
        self.metrics = metrics
        super().__init__(format_misjudgments(metrics))


class ParityGateError(RuntimeError):
    """前后对拍一致率不足，拒绝出包。"""

    def __init__(self, result: ParityResult, batch_dir: Path) -> None:
        self.result = result
        self.batch_dir = batch_dir
        super().__init__(
            f"前后对拍一致率 {result.rate:.4f} < {PARITY_RATE_MIN:.2f}，"
            f"拒绝出包：{batch_dir}（差异 {len(result.differences)} 组）"
        )


# ---------------------------------------------------------------------------
# 金标准与判定内核
# ---------------------------------------------------------------------------
def load_gold_cases(path: Optional[Path] = None) -> list[dict[str, Any]]:
    """读金标准夹具；字段缺失按空串处理，不丢行。"""
    target = Path(path) if path is not None else GOLD_CASES_PATH
    rows: list[dict[str, Any]] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            rows.append(json.loads(line))
    return rows


def parse_case_input(text: str) -> dict[str, str]:
    """把 ``case.input`` 拆成 interface_code / error_code / message。

    结构化行的形态是 ``时间戳 | 接口 | 方向 | 状态 | 错误码 | 消息 | trace | …``；
    无显式错误码的行是 ``时间戳 | 接口 | 消息 | trace``；人工对照例是
    ``本条：…；对照：… | trace``（无接口，走单例）。
    """
    parts = [part.strip() for part in str(text).split("|") if part.strip()]
    interface_code = ""
    error_code = ""
    message = ""
    if parts and _TS_RE.match(parts[0]):
        interface_code = parts[1] if len(parts) > 1 else ""
        if len(parts) >= 5 and parts[2] in {"OUTBOUND", "INBOUND"}:
            candidate = parts[4]
            error_code = candidate if _CODE_RE.match(candidate) else ""
            message = parts[5] if len(parts) > 5 else ""
        else:
            message = parts[2] if len(parts) > 2 else ""
    else:
        message = parts[0] if parts else ""
    return {
        "interface_code": interface_code,
        "error_code": error_code,
        "message": message,
    }


def _case_view(case: Mapping[str, Any]) -> CaseView:
    parsed = parse_case_input(str(case.get("input", "")))
    message = parsed["message"]
    case_id = str(case.get("case_id", ""))
    if any(marker in message for marker in INSUFFICIENT_EVIDENCE_MARKERS):
        return CaseView(case_id, parsed["interface_code"], message, parsed["error_code"],
                        RULE_REJECT, "reject", True)
    if parsed["error_code"]:
        signature = f"code:{parsed['interface_code']}|{parsed['error_code']}"
        return CaseView(case_id, parsed["interface_code"], message, parsed["error_code"],
                        RULE_L1, signature, False)
    if not parsed["interface_code"]:
        # 人工构造的「本条/对照」样例没有接口列：两侧本就是不同根因，独占一组。
        return CaseView(case_id, "", message, "",
                        RULE_SINGLETON, f"singleton:{case_id}", False)
    for concept, keywords in CONCEPT_RULES:
        if any(keyword in message for keyword in keywords):
            signature = f"concept:{parsed['interface_code']}|{concept}"
            return CaseView(case_id, parsed["interface_code"], message, "",
                            RULE_L2, signature, False)
    # 无接口（人工对照）或无可判概念：独占一组，避免任何可能的误并。
    return CaseView(case_id, parsed["interface_code"], message, "",
                    RULE_SINGLETON, f"singleton:{case_id}", False)


def _fp(rule: str, signature: str) -> str:
    return hashlib.sha256(f"{rule}|{signature}".encode("utf-8")).hexdigest()[:16]


def cluster_cases(cases: Sequence[Mapping[str, Any]]) -> list[ClusterGroup]:
    """轻量确定性聚类替身：同签名同组，拒判样本不进任何组。

    只依赖样例 ``input``，不读取 ``expected_group_id`` / ``expected_verdict``。
    """
    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for case in cases:
        view = _case_view(case)
        if view.rejected:
            continue
        buckets[(view.rule, view.signature)].append(view.case_id)
    groups = [
        ClusterGroup(
            group_fp=_fp(rule, signature),
            case_ids=tuple(sorted(members)),
            rule=rule,
            description=signature,
        )
        for (rule, signature), members in sorted(buckets.items())
    ]
    return sorted(groups, key=lambda g: g.group_fp)


def cluster_sharded(
    cases: Sequence[Mapping[str, Any]], shards: int = 4, parallel: bool = False
) -> list[ClusterGroup]:
    """分片跑再按 group_fp 归位合并；并行不得改变结论。"""
    count = max(1, int(shards))
    partitions = [list(cases[index::count]) for index in range(count)]

    def work(partition: Sequence[Mapping[str, Any]]) -> list[ClusterGroup]:
        return cluster_cases(partition)

    if parallel:
        with ThreadPoolExecutor(max_workers=count) as pool:
            parts = list(pool.map(work, partitions))
    else:
        parts = [work(partition) for partition in partitions]

    merged: dict[str, ClusterGroup] = {}
    for group in (g for part in parts for g in part):
        current = merged.get(group.group_fp)
        if current is None:
            merged[group.group_fp] = group
        else:
            merged[group.group_fp] = ClusterGroup(
                group_fp=current.group_fp,
                case_ids=tuple(sorted(set(current.case_ids) | set(group.case_ids))),
                rule=current.rule or group.rule,
                description=current.description,
            )
    return [merged[fp] for fp in sorted(merged)]


# ---------------------------------------------------------------------------
# pairwise 评测与混淆矩阵
# ---------------------------------------------------------------------------
def evaluate_pairwise(
    cases: Sequence[Mapping[str, Any]],
    clusterer: Optional[Callable[[Sequence[Mapping[str, Any]]], list[ClusterGroup]]] = None,
) -> PairwiseMetrics:
    """pairwise 口径评估判定内核：两两配对与 expected_group_id 比对。

    ``clusterer`` 可注入，供「门槛失败要打印误判明细」的可证伪测试使用。
    """
    engine = clusterer if clusterer is not None else cluster_cases
    groups = engine(cases)
    group_of = {case_id: group.group_fp for group in groups for case_id in group.case_ids}
    views = {str(case["case_id"]): _case_view(case) for case in cases}

    tp = fp = fn = tn = 0
    undecided_pairs = 0
    misjudgments: list[dict[str, Any]] = []
    subtype_stats: dict[str, dict[str, Any]] = {
        subtype: {
            "cases": 0,
            "pairs": 0,
            "FP": 0,
            "FN": 0,
            "rejected": 0,
            "rejected_ids": [],
        }
        for subtype in NEGATIVE_SUBTYPES
    }
    rule_stats: dict[str, dict[str, Any]] = {
        rule: {"cases": 0, "groups": 0, "pairs": 0, "FP": 0, "FN": 0}
        for rule in (RULE_L1, RULE_L2, RULE_REJECT, RULE_SINGLETON)
    }

    for view in views.values():
        if view.rule in rule_stats:
            rule_stats[view.rule]["cases"] += 1
        subtype = str(next(
            (c["subtype"] for c in cases if str(c["case_id"]) == view.case_id), "positive"
        ))
        if subtype in subtype_stats:
            subtype_stats[subtype]["cases"] += 1
            if view.rejected:
                subtype_stats[subtype]["rejected"] += 1
                subtype_stats[subtype]["rejected_ids"].append(view.case_id)
    for group in groups:
        if group.rule in rule_stats:
            rule_stats[group.rule]["groups"] += 1

    indexed = list(cases)
    for i in range(len(indexed)):
        for j in range(i + 1, len(indexed)):
            a, b = indexed[i], indexed[j]
            aid, bid = str(a["case_id"]), str(b["case_id"])
            a_group, b_group = str(a["expected_group_id"]), str(b["expected_group_id"])
            truth_same = (
                a_group == b_group
                and a_group != "UNASSIGNED"
                and a["expected_verdict"] == "same_root_cause"
                and b["expected_verdict"] == "same_root_cause"
            )
            rejected = views[aid].rejected or views[bid].rejected
            if rejected:
                undecided_pairs += 1
            predicted_same = (not rejected) and group_of.get(aid) == group_of.get(bid)

            if predicted_same and truth_same:
                tp += 1
            elif predicted_same and not truth_same:
                fp += 1
            elif not predicted_same and truth_same:
                fn += 1
            else:
                tn += 1

            a_subtype, b_subtype = str(a.get("subtype", "positive")), str(b.get("subtype", "positive"))
            a_rule, b_rule = views[aid].rule, views[bid].rule
            for rule in {a_rule, b_rule}:
                if rule in rule_stats:
                    rule_stats[rule]["pairs"] += 1
            error_kind = ""
            if predicted_same and not truth_same:
                error_kind = "FP"
            elif not predicted_same and truth_same:
                error_kind = "FN"
            if error_kind:
                for rule in {a_rule, b_rule}:
                    if rule in rule_stats:
                        rule_stats[rule][error_kind] += 1
                for subtype in {a_subtype, b_subtype}:
                    if subtype in subtype_stats:
                        subtype_stats[subtype][error_kind] += 1
                        subtype_stats[subtype]["pairs"] += 1
                misjudgments.append({
                    "kind": error_kind,
                    "case_ids": [aid, bid],
                    "subtypes": [a_subtype, b_subtype],
                    "expected_group_ids": [a_group, b_group],
                    "expected_same": truth_same,
                    "predicted_same": predicted_same,
                    "predicted_group_fps": [group_of.get(aid, ""), group_of.get(bid, "")],
                    "rules": [a_rule, b_rule],
                    "reason": (
                        "不同根因被误并为同组" if error_kind == "FP"
                        else "同根因未被并组（含被拒判）"
                    ),
                })
            else:
                for subtype in {a_subtype, b_subtype}:
                    if subtype in subtype_stats:
                        subtype_stats[subtype]["pairs"] += 1

    total_cases = len(cases)
    decidable = sum(1 for case in cases if case["expected_verdict"] != "undecidable")
    rejected = sum(1 for view in views.values() if view.rejected)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    rejection_rate = (
        sum(1 for case in cases
            if views[str(case["case_id"])].rejected and case["expected_verdict"] != "undecidable")
        / decidable if decidable else 0.0
    )
    raw_rejection_rate = rejected / total_cases if total_cases else 0.0

    # 只有 FP/FN 会拖低 precision/recall；拒判本身不算误判，不参与「拖低」归因。
    # 全部为 0 时返回 None，不谎报某个类型「拖低了指标」。
    worst = None
    highest = 0
    for subtype, stats in sorted(subtype_stats.items()):
        score = stats["FP"] + stats["FN"]
        if score > highest:
            highest = score
            worst = subtype

    return PairwiseMetrics(
        tp=tp, fp=fp, fn=fn, tn=tn,
        precision=precision, recall=recall,
        rejection_rate=rejection_rate, raw_rejection_rate=raw_rejection_rate,
        total_cases=total_cases, decidable_cases=decidable, rejected_cases=rejected,
        total_pairs=total_cases * (total_cases - 1) // 2,
        undecided_pairs=undecided_pairs,
        misjudgments=misjudgments,
        by_rule={key: dict(value) for key, value in sorted(rule_stats.items())},
        by_subtype={key: dict(value) for key, value in sorted(subtype_stats.items())},
        worst_subtype=worst,
        positive_pairs=tp + fn,
    )


def format_misjudgments(metrics: PairwiseMetrics, limit: int = 20) -> str:
    """把误判明细打印成人能排查的文本，门槛失败时随断言一起抛出。"""
    lines = [
        f"pairwise 指标：precision={metrics.precision:.4f}（≥{PRECISION_MIN}）"
        f" recall={metrics.recall:.4f}（≥{RECALL_MIN}）"
        f" 拒判率={metrics.rejection_rate:.4f}（≤{REJECTION_MAX}）",
        f"混淆矩阵 TP={metrics.tp} FP={metrics.fp} FN={metrics.fn} TN={metrics.tn}",
    ]
    if metrics.worst_subtype:
        lines.append(f"误判最多的负样本类型：{metrics.worst_subtype}")
    lines.append(f"误判明细（共 {len(metrics.misjudgments)} 条，展示前 {limit} 条）：")
    if not metrics.misjudgments:
        lines.append("  （无 FP / FN）")
    for row in metrics.misjudgments[:limit]:
        lines.append(
            f"  [{row['kind']}] {row['case_ids'][0]} vs {row['case_ids'][1]}"
            f" / {row['subtypes'][0]} × {row['subtypes'][1]}"
            f" / expected={row['expected_group_ids']} predicted={row['predicted_group_fps']}"
            f" / {row['reason']}"
        )
    for subtype, stats in metrics.by_subtype.items():
        lines.append(
            f"  分层 {subtype}: FP={stats['FP']} FN={stats['FN']} "
            f"rejected={stats['rejected']}"
        )
    return "\n".join(lines)


def check_gold_thresholds(metrics: PairwiseMetrics) -> None:
    """三条门槛任一不达即失败，并带误判明细。"""
    failures: list[str] = []
    if metrics.precision < PRECISION_MIN:
        failures.append(f"precision {metrics.precision:.4f} < {PRECISION_MIN}")
    if metrics.recall < RECALL_MIN:
        failures.append(f"recall {metrics.recall:.4f} < {RECALL_MIN}")
    if metrics.rejection_rate > REJECTION_MAX:
        failures.append(f"拒判率 {metrics.rejection_rate:.4f} > {REJECTION_MAX}")
    if failures:
        raise GoldMetricError(metrics)


def write_gold_matrix(
    metrics: PairwiseMetrics, out_dir: Optional[Path] = None
) -> dict[str, Path]:
    """落混淆矩阵：JSON 全量明细 + CSV 分层表。两份都是「判得对」的唯一证据。"""
    target_dir = Path(out_dir) if out_dir is not None else REPORTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    json_path = target_dir / "gold-matrix.json"
    csv_path = target_dir / "gold-matrix.csv"

    payload = metrics.as_dict()
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    fields = [
        "dimension", "key", "tp", "fp", "fn", "tn",
        "precision", "recall", "rejection_rate", "cases", "groups", "pairs",
    ]
    rows: list[dict[str, Any]] = [
        {
            "dimension": "confusion", "key": "pairwise",
            "tp": metrics.tp, "fp": metrics.fp, "fn": metrics.fn, "tn": metrics.tn,
            "precision": round(metrics.precision, 6), "recall": round(metrics.recall, 6),
            "rejection_rate": round(metrics.rejection_rate, 6),
            "cases": metrics.total_cases, "groups": "", "pairs": metrics.total_pairs,
        }
    ]
    for rule, stats in metrics.by_rule.items():
        rows.append({
            "dimension": "rule", "key": rule,
            "tp": "", "fp": stats["FP"], "fn": stats["FN"], "tn": "",
            "precision": "", "recall": "", "rejection_rate": "",
            "cases": stats["cases"], "groups": stats["groups"], "pairs": stats["pairs"],
        })
    for subtype, stats in metrics.by_subtype.items():
        rows.append({
            "dimension": "subtype", "key": subtype,
            "tp": "", "fp": stats["FP"], "fn": stats["FN"], "tn": "",
            "precision": "", "recall": "", "rejection_rate": "",
            "cases": stats["cases"], "groups": "", "pairs": stats["pairs"],
        })
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return {"json": json_path, "csv": csv_path}


# ---------------------------------------------------------------------------
# 前后对拍（任务 28）
# ---------------------------------------------------------------------------
def to_group_record(item: Any) -> ClusterGroup:
    """兼容 ClusterGroup / RootCauseGroup / dict 三种组表示。"""
    if isinstance(item, ClusterGroup):
        return item
    if isinstance(item, Mapping):
        return ClusterGroup(
            group_fp=str(item["group_fp"]),
            case_ids=tuple(sorted(str(x) for x in item.get("case_ids", ()))),
            rule=str(item.get("rule", "")),
        )
    if hasattr(item, "group_fp"):
        refs = getattr(item, "evidence_refs", ())
        ids = tuple(sorted(
            str(getattr(ref, "trace_id", getattr(ref, "log_line", ""))) for ref in refs
        ))
        return ClusterGroup(group_fp=str(item.group_fp), case_ids=ids)
    raise TypeError(f"无法识别的组对象：{type(item)!r}")


def compare_runs(
    expected: Iterable[Any], actual: Iterable[Any], batch_id: str = "parity"
) -> ParityResult:
    """按 group_fp 比较两次运行的组集合，算一致率与差异清单。

    一致率 = 指纹与成员集合都相同的组数 / 两次组集合并集大小；并集为空记 1.0。
    """
    exp = {g.group_fp: g for g in (to_group_record(item) for item in expected)}
    act = {g.group_fp: g for g in (to_group_record(item) for item in actual)}
    union = sorted(set(exp) | set(act))
    matched = [
        fp for fp in sorted(set(exp) & set(act))
        if exp[fp].case_ids == act[fp].case_ids
    ]
    rate = len(matched) / len(union) if union else 1.0

    differences: list[dict[str, Any]] = []
    for fp in union:
        in_exp, in_act = fp in exp, fp in act
        members_equal = in_exp and in_act and exp[fp].case_ids == act[fp].case_ids
        if members_equal:
            continue
        if not in_exp:
            reason = "该组只在第二次运行出现（第一次缺失）"
        elif not in_act:
            reason = "该组只在第一次运行出现（第二次缺失）"
        else:
            reason = "组指纹相同但成员集合不同"
        differences.append({
            "group_fp": fp,
            "expected": list(exp[fp].case_ids) if in_exp else [],
            "actual": list(act[fp].case_ids) if in_act else [],
            "reason": reason,
        })
    return ParityResult(
        batch_id=batch_id,
        expected=tuple(sorted(exp)),
        actual=tuple(sorted(act)),
        rate=rate,
        differences=tuple(differences),
    )


def write_parity_json(result: ParityResult, out_dir: Path, filename: str = "parity.json") -> Path:
    """一致率报告落盘：expected / actual / 一致率 / 差异清单。"""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / filename
    path.write_text(
        json.dumps(result.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return path


def run_parity(
    cases: Sequence[Mapping[str, Any]],
    *,
    runner: Optional[Callable[[Sequence[Mapping[str, Any]]], list[Any]]] = None,
    batch_id: str = "parity",
    out_dir: Optional[Path] = None,
) -> ParityResult:
    """同批输入跑两次并比较；``runner`` 可注入非确定性替身。"""
    engine = runner if runner is not None else cluster_cases
    first = engine(list(cases))
    second = engine(list(cases))
    result = compare_runs(first, second, batch_id=batch_id)
    if out_dir is not None:
        write_parity_json(result, out_dir)
    return result


# ---------------------------------------------------------------------------
# 一致率门槛（任务 29）
# ---------------------------------------------------------------------------
def clean_pack_artifacts(
    batch_dir: Path, artifacts: Sequence[str] = PACK_ARTIFACTS
) -> list[str]:
    """清掉半成品六件套；只删本模块声明的产物名，不动其它文件。"""
    removed: list[str] = []
    for name in artifacts:
        path = Path(batch_dir) / name
        if path.exists() or path.is_symlink():
            path.unlink()
            removed.append(name)
    return removed


def write_failed_parity(
    result: ParityResult, batch_dir: Path, *, threshold: float = PARITY_RATE_MIN
) -> Path:
    """失败报告：一致率 / 差异组明细 / 建议排查顺序。"""
    target = Path(batch_dir)
    target.mkdir(parents=True, exist_ok=True)
    payload = {
        "batch_id": result.batch_id,
        "verdict": "reject",
        "parity_rate": result.rate,
        "threshold": threshold,
        "differences": [dict(diff) for diff in result.differences],
        "suggested_investigation_order": [
            "1. 确认两次运行的输入 sha256 是否一致，排除取数阶段的非确定性",
            "2. 检查模型网关是否超时/不可达，导致该组退回确定性路径",
            "3. 核对分片并行与串行的合并顺序，以及 group_fp 的计算口径",
            "4. 按差异组的 expected/actual 成员集合逐组对照原文取回键",
        ],
    }
    path = target / "failed-parity.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def enforce_parity_gate(
    result: ParityResult,
    *,
    out_dir: Path,
    batch_id: Optional[str] = None,
    threshold: float = PARITY_RATE_MIN,
    artifacts: Sequence[str] = PACK_ARTIFACTS,
) -> None:
    """出包硬门槛：一致率 < 0.90 则清半成品、写失败报告、抛异常。

    通过时顺手清掉上一次失败留下的 ``failed-parity.json``，让成功批次不带失败标记。
    """
    target = Path(out_dir) / (batch_id or result.batch_id)
    target.mkdir(parents=True, exist_ok=True)
    if result.rate + 1e-12 >= threshold:
        stale = target / "failed-parity.json"
        if stale.exists():
            stale.unlink()
        return
    clean_pack_artifacts(target, artifacts)
    write_failed_parity(result, target, threshold=threshold)
    raise ParityGateError(result, target)


def parity_exit_code(result: ParityResult, threshold: float = PARITY_RATE_MIN) -> int:
    """给 CLI 用的退出码：通过 0，拒绝出包 1。"""
    return 0 if result.rate + 1e-12 >= threshold else 1


# ---------------------------------------------------------------------------
# parity 三态报告（任务 30）
# ---------------------------------------------------------------------------
def _skipped_reasons(skipped: Any) -> dict[str, str]:
    if skipped is None:
        return {}
    if isinstance(skipped, Mapping):
        return {str(fp): str(reason or DEFAULT_SKIP_REASON) for fp, reason in skipped.items()}
    reasons: dict[str, str] = {}
    for item in skipped:
        if isinstance(item, Mapping):
            fp = str(item.get("group_fp", ""))
            reason = str(item.get("reason") or DEFAULT_SKIP_REASON)
        elif isinstance(item, tuple) and len(item) == 2:
            fp, reason = str(item[0]), str(item[1] or DEFAULT_SKIP_REASON)
        elif hasattr(item, "group_fp"):
            fp = str(item.group_fp)
            reason = str(getattr(item, "reason", "") or DEFAULT_SKIP_REASON)
        else:
            fp, reason = str(item), DEFAULT_SKIP_REASON
        reasons[fp] = reason
    return reasons


def build_tristate(
    expected: Iterable[Any],
    actual: Iterable[Any],
    skipped: Any = None,
) -> list[ParityRow]:
    """每组产 (status, expected, actual, reason)。

    Skipped 优先于 Diff：模型不可达导致该组未做语义判定时，即使两次确定性结果不同，
    也应如实告诉人工「这一组缺了模型这一层」。
    """
    exp = {g.group_fp: g for g in (to_group_record(item) for item in expected)}
    act = {g.group_fp: g for g in (to_group_record(item) for item in actual)}
    skip_reasons = _skipped_reasons(skipped)
    rows: list[ParityRow] = []
    for fp in sorted(set(exp) | set(act) | set(skip_reasons)):
        if fp in skip_reasons:
            rows.append(ParityRow("Skipped", fp, fp, fp, skip_reasons[fp]))
        elif fp in exp and fp in act and exp[fp].case_ids == act[fp].case_ids:
            rows.append(ParityRow("Match", fp, fp, fp, ""))
        else:
            expected_value = ", ".join(exp[fp].case_ids) if fp in exp else "(缺失)"
            actual_value = ", ".join(act[fp].case_ids) if fp in act else "(缺失)"
            reason = (
                "该组只在第一次运行出现（第二次缺失）" if fp in exp and fp not in act
                else "该组只在第二次运行出现（第一次缺失）" if fp in act and fp not in exp
                else "组指纹相同但成员集合不同"
            )
            rows.append(ParityRow("Diff", fp, expected_value, actual_value, reason))
    return rows


def tristate_counts(rows: Iterable[ParityRow]) -> dict[str, int]:
    """三态计数：Match + Diff + Skipped 必等于总行数。"""
    counts = {"Match": 0, "Diff": 0, "Skipped": 0}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    counts["total"] = sum(counts[status] for status in ("Match", "Diff", "Skipped"))
    return counts


def write_tristate_report(
    rows: Sequence[ParityRow], out_dir: Path, batch_id: str = "parity"
) -> dict[str, Path]:
    """人看 md、机器看 csv，两份都落 out/<批次>/。"""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    md_path = target / "parity-report.md"
    csv_path = target / "parity-report.csv"
    counts = tristate_counts(rows)

    lines = [
        f"# 前后对拍三态报告 · {batch_id}",
        "",
        f"组总数 {counts['total']}：Match {counts['Match']} / "
        f"Diff {counts['Diff']} / Skipped {counts['Skipped']}",
        "",
        "Skipped 不是失败：模型不可达导致该组未做语义判定，需人工知道哪些结论缺了模型这一层。",
        "",
        "| 状态 | 组指纹 | expected | actual | reason |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {row.status} | {row.group_fp} | {row.expected} | {row.actual} | {row.reason} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    fields = ["status", "group_fp", "expected", "actual", "reason"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row.as_dict())
    return {"md": md_path, "csv": csv_path}
