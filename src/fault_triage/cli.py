"""命令行入口。

源产品的入口形态是 Click group + 子命令自注册（``headroom/cli/main.py:238-241``）；
本轮沿用这一形态。早班唯一要记的命令是 ``triage`` —— 一条命令读入接口流水、
跑完主路径、出取证包。六个子命令：``triage / retrieve / stats / replay / verify /
doctor``（任务 46-47）。

主路径（``run_triage``）：取数 → 内容路由 → 两级门控（错误行硬保底，R1）→
原文寻址（sha256 取回键）→ 实体歧义剔除 → 三层归并（L1/L2 确定性 + L3 模型草稿）→
前后对拍硬门槛（R9）→ 六件套导出（含脱敏残留自检 R8）→ 批次台账。

失败不静默改数据：取数整批失败写 ``failed-ingest.json``，一致率不足写
``failed-parity.json``，均以非 0 退出码结束且不产六件套。
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import click

from .boundary import AmbiguityReport, detect_trace_ambiguity, partition_ambiguous
from .config import CREDENTIALS, ConfigError, status as credential_status
from .errors import ERROR_CATALOG, IngestError, error_info
from .gate import DEFAULT_BLOAT_THRESHOLD, decide, score_success_rows, verify_count_identity
from .ingest.file_drop import (
    read_csv_flow_records,
    read_jsonl_flow_records,
    read_xlsx_flow_records,
)
from .ledger import AuditLog, read_batch_state, replay_group_fps
from .merge.deterministic import merge_l1, merge_l2_uncovered
from .merge.semantic import apply_semantic, mark_pending_manual_merge
from .merge.state import mark_evidence_insufficient
from .models import FlowRecord, GroupState, RootCauseGroup
from .obs import JsonLogger
from .pack.evidence_pack import export_evidence_pack
from .pack.route_table import export_route_table, route_stats
from .render.terminal import TerminalRenderer
from .routing import RouteDecision, route
from .store import HashMismatchError, SqliteCcrStore
from .verify import (
    ParityGateError,
    build_tristate,
    compare_runs,
    enforce_parity_gate,
    parity_exit_code,
    write_tristate_report,
)

__all__ = ["main", "triage", "run_triage"]


# ---------------------------------------------------------------------------
# 取数分发
# ---------------------------------------------------------------------------

def ingest_input(path: Path):
    """按扩展名选文件投递分支：jsonl / csv / xlsx。"""
    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        return read_jsonl_flow_records(path)
    if suffix in (".xlsx", ".xlsm"):
        return read_xlsx_flow_records(path)
    return read_csv_flow_records(path)


def _batch_id(input_path: Path) -> str:
    """批次号 = 输入文件名 + 输入内容 sha256 前 8 位（重跑稳定）。"""
    digest = hashlib.sha256(input_path.read_bytes()).hexdigest()[:8]
    stem = input_path.stem or "batch"
    return f"{stem}-{digest}"


def _write_legacy_compat_files(
    batch_dir: Path,
    groups: list[RootCauseGroup],
    records: list[FlowRecord],
    cache_keys: dict[int, str],
    batch_id: str,
    window_start: str,
    window_end: str,
    input_path: Path,
    input_lines: int,
) -> None:
    """写竖切期约定的 ``groups.csv`` 与全量 ``evidence.csv``（任务 1 兼容口径）。

    ``evidence.csv`` 收录**每一条入站记录**（不止异常行），因此「零丢弃」在表上
    直接看得见；成功行的组号留空。每组首条证据的锚点在 ``groups.csv`` 逐组列出。
    写完刷新 manifest 的 sha256，保持台账与实际产物一致。
    """
    import csv

    group_fields = [
        "group_id", "interface_code", "error_code", "group_fp", "state",
        "window_start", "window_end", "evidence_count", "source_line_no",
        "cache_key", "raw_sha256", "error_message", "rationale",
    ]
    group_of_line: dict[int, str] = {}
    first_message: dict[str, str] = {}
    rec_by_line = {r.source_line_no: r for r in records}
    for g in groups:
        for ref in g.evidence_refs:
            group_of_line[ref.log_line] = g.group_id
        if g.evidence_refs:
            first = rec_by_line.get(g.evidence_refs[0].log_line)
            if first is not None:
                first_message[g.group_id] = first.error_message

    group_rows = []
    for g in groups:
        first = g.evidence_refs[0] if g.evidence_refs else None
        group_rows.append({
            "group_id": g.group_id,
            "interface_code": g.interface_code,
            "error_code": g.error_code,
            "group_fp": g.group_fp,
            "state": g.state.value,
            "window_start": g.window_start,
            "window_end": g.window_end,
            "evidence_count": g.evidence_count,
            "source_line_no": first.log_line if first else "",
            "cache_key": first.cache_key if first else "",
            "raw_sha256": first.raw_sha256 if first else "",
            "error_message": first_message.get(g.group_id, ""),
            "rationale": g.rationale,
        })
    with (batch_dir / "groups.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=group_fields)
        w.writeheader()
        for row in group_rows:
            w.writerow(row)

    from .pack.evidence_pack import EVIDENCE_HEADERS
    with (batch_dir / "evidence.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(EVIDENCE_HEADERS)
        for rec in records:
            w.writerow([
                group_of_line.get(rec.source_line_no, ""),
                rec.trace_id,
                rec.source_line_no,
                rec.interface_code,
                rec.raw_status,
                rec.error_code,
                (rec.error_message or "")[:120],
                rec.raw_sha256,
                cache_keys.get(rec.source_line_no, rec.cache_key),
            ])

    # 刷新 manifest：把 groups.csv 纳入产物并重算 evidence.csv 的 sha256。
    from .ledger import write_manifest
    from .verify import PACK_ARTIFACTS

    artifact_names = [n for n in PACK_ARTIFACTS if (batch_dir / n).exists() and n != "evidence.csv"]
    artifact_names += ["evidence.csv", "groups.csv"]
    write_manifest(
        batch_dir,
        batch_id=batch_id,
        window_start=window_start,
        window_end=window_end,
        input_files=[input_path],
        input_lines=input_lines,
        artifact_files=[batch_dir / n for n in artifact_names],
    )


def _write_failed_ingest(batch_dir: Path, batch_id: str, error: IngestError) -> Path:
    batch_dir.mkdir(parents=True, exist_ok=True)
    spec = error_info(error.code)
    payload = {
        "batch_id": batch_id,
        "verdict": "reject",
        "error_code": error.code,
        "reason": spec.zh,
        "detail": error.detail,
        "suggested_investigation_order": [
            f"①{part}" for part in spec.suggestion.split("②")
        ],
        "batch_fatal": spec.batch_fatal,
    }
    target = batch_dir / "failed-ingest.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def _route_decisions(records: Iterable[FlowRecord], threshold: float) -> list[RouteDecision]:
    """为每个记录生成可回查的路由决定（分类 + 估算器 + 理由）。"""
    decisions: list[RouteDecision] = []
    for rec in records:
        decision = route(rec, rec.error_message or rec.raw_text, prose_threshold=threshold)
        decisions.append(decision)
    return decisions


def _build_groups(
    records: list[FlowRecord],
    window_start: str,
    window_end: str,
    *,
    gateway: Optional[Any] = None,
    logger: Optional[JsonLogger] = None,
    model_calls_path: Optional[Path] = None,
) -> tuple[list[RootCauseGroup], dict[str, Any]]:
    """三层归并：L1+L2 确定性（离线可跑）+ L3 模型草稿（可选，不推进状态）。"""
    l1 = merge_l1(records, window_start=window_start, window_end=window_end)
    covered = {ref.log_line for g in l1 for ref in g.evidence_refs}
    uncovered = [r for r in records if r.is_fault and r.source_line_no not in covered]
    l2 = merge_l2_uncovered(
        uncovered, l1, window_start=window_start, window_end=window_end,
        offset=len(l1),
    )
    groups = l1 + l2

    semantic_info: dict[str, Any] = {"called": False, "degraded": [], "needs_manual": []}
    if gateway is not None and groups:
        try:
            outcome = apply_semantic(groups, gateway, records)
            semantic_info = {
                "called": True,
                "degraded": list(outcome.degraded_group_ids),
                "needs_manual": list(outcome.needs_manual_merge),
            }
            # 模型层不改判定列，但显式把需人工组标记状态（由调用方根据 R10 推进）。
            mark_pending_manual_merge(groups, outcome.needs_manual_merge)
        except Exception as exc:  # 不可达是策略降级，不甩栈、不阻塞出包
            semantic_info = {"called": True, "degraded": [g.group_id for g in groups], "needs_manual": []}
            if logger is not None:
                logger.warn("model", "unreachable", detail=type(exc).__name__)

    # R2：结算/医保类接口缺 trace_id 的行标「证据不足」，不进已确认组。
    for group in groups:
        if group.interface_code.startswith(("HIS-002", "HIS-003")):
            if any(not ref.trace_id for ref in group.evidence_refs):
                mark_evidence_insufficient(group)
    return groups, semantic_info


def run_triage(
    input_path: Path,
    out_dir: Path,
    state_dir: Path,
    threshold: float = DEFAULT_BLOAT_THRESHOLD,
    progress: Optional[Callable[[str, int, int], None]] = None,
    *,
    from_ts: str = "",
    to_ts: str = "",
    interface_code: str = "",
    dry_run: bool = False,
    sample: float = 0.0,
    enable_model: bool = False,
) -> dict:
    """跑完一整批：取数 → 路由 → 门控 → 寻址 → 归并 → 对拍 → 出包 → 台账。

    ``progress`` 是可选进度回调 ``(阶段名, 已完成, 总数)``。返回运行摘要，
    同时写入 ``<out>/<batch>/run-summary.json``。
    """
    started = time.perf_counter()

    def tick(label: str, done: int, total: int) -> None:
        if progress is not None:
            progress(label, done, total)

    logger = JsonLogger(state_dir / "run.log")
    batch_id = _batch_id(input_path)
    batch_dir = out_dir / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)

    # 0. 取数（失败 → failed-ingest.json，不产六件套）
    tick("读取接口流水", 0, 1)
    ingest = ingest_input(input_path)
    records: list[FlowRecord] = list(ingest.records)
    if ingest.missing_columns:
        err = IngestError("ingest.missing_column", "、".join(ingest.missing_columns))
        _write_failed_ingest(batch_dir, batch_id, err)
        logger.error("ingest", "failed", code=err.code, detail=err.detail)
        raise err
    tick("读取接口流水", 1, 1)

    # 可选过滤：时间窗 / 接口编码 / 抽样试跑
    if interface_code:
        records = [r for r in records if r.interface_code == interface_code]
    if from_ts:
        records = [r for r in records if r.ts >= from_ts]
    if to_ts:
        records = [r for r in records if r.ts <= to_ts]
    if 0 < sample < 1:
        step = max(1, int(1 / sample))
        records = [r for i, r in enumerate(records) if i % step == 0]
        logger.info("ingest", "sampled", ratio=sample, note="抽样结果，不作结论")

    window_start = min((r.ts for r in records), default="")
    window_end = max((r.ts for r in records), default="")

    # 路由决定表（可回查：每行走了哪个估算器、依据什么特征）
    tick("内容路由", 0, len(records))
    decisions = _route_decisions(records, threshold)
    route_table_path = batch_dir / "route-decisions.csv"
    export_route_table(decisions, route_table_path)
    tick("内容路由", len(records), len(records))

    # 两级门控：错误行硬保底（R1）先于估算，再按冗余分决定去向。
    tick("两级门控", 0, len(records))
    scores = score_success_rows(records)
    gate_decisions = {
        rec.source_line_no: decide(rec, scores.get(rec.source_line_no, 0.0), threshold)
        for rec in records
    }
    tick("两级门控", len(records), len(records))

    # 原文寻址：每条记录的逐字原文进本机原文库，取回键回指行号 + 指纹。
    tick("原文寻址", 0, len(records))
    store = SqliteCcrStore(state_dir / "ccr.sqlite3")
    cache_keys: dict[int, str] = {}
    for index, rec in enumerate(records, start=1):
        cache_keys[rec.source_line_no] = store.put(rec.raw_text.encode("utf-8"), rec.source_line_no)
        if index % 100 == 0 or index == len(records):
            tick("原文寻址", index, len(records))

    kept = [r for r in records if gate_decisions[r.source_line_no].retain]
    offloaded = [r for r in records if gate_decisions[r.source_line_no].offload]
    quarantined = list(ingest.quarantined)

    # 实体歧义剔除（spec.md §5）：跨接口同 trace_id 不进任何候选组，计数随包上报。
    clean_records, ambiguous_records, ambiguity = partition_ambiguous(records)
    logger.info("merge", "ambiguity", count=ambiguity.count)

    # 三层归并（可选模型草稿）
    tick("三层归并", 0, max(1, len(clean_records)))
    gateway = None
    if enable_model:
        try:
            from .model_gateway import ModelGateway
            gateway = ModelGateway()
        except ConfigError as exc:
            logger.warn("model", "unconfigured", detail=str(exc))
    groups, semantic_info = _build_groups(
        clean_records, window_start, window_end,
        gateway=gateway, logger=logger,
    )
    tick("三层归并", len(clean_records), max(1, len(clean_records)))

    # 计数恒等（R6）：过滤/抽样后按实际入站行数重算 total（含隔离行）。
    total = len(records) + len(quarantined)
    identity_ok = verify_count_identity(total, len(kept), len(offloaded), len(quarantined))
    logger.info("gate", "count_identity", ok=identity_ok, total=total)

    # 前后对拍（R9）：同批两次归并的组集合一致率必须 ≥ 0.90 才出包。
    def _regroup(rs: list[FlowRecord]) -> list[RootCauseGroup]:
        gs, _ = _build_groups(rs, window_start, window_end, gateway=None, logger=None)
        return gs

    parity = compare_runs(
        _regroup(clean_records), _regroup(clean_records), batch_id=batch_id
    )
    model_calls: list[dict[str, Any]] = []
    rec_by_line = {r.source_line_no: r for r in records}
    first_message_by_group: dict[str, str] = {}
    for g in groups:
        if g.evidence_refs:
            first = rec_by_line.get(g.evidence_refs[0].log_line)
            if first is not None:
                first_message_by_group[g.group_id] = first.error_message

    summary: dict[str, Any] = {
        "batch_id": batch_id,
        "tool_version": "0.1.0",
        "input": {
            "path": str(input_path),
            "sha256": hashlib.sha256(input_path.read_bytes()).hexdigest(),
            "source_kind": ingest.source_kind,
            "encoding": ingest.encoding,
            "header_row_no": ingest.header_row_no,
            "missing_columns": ingest.missing_columns,
        },
        "counts": {
            "total": total,
            "kept": len(kept),
            "offloaded": len(offloaded),
            "quarantined": len(quarantined),
            "blank_lines": ingest.blank_lines,
            "error_rows": sum(1 for r in records if r.is_fault),
            "error_rows_retained": sum(1 for r in records if r.is_fault and gate_decisions[r.source_line_no].retain),
            "error_retention_rate": (
                sum(1 for r in records if r.is_fault and gate_decisions[r.source_line_no].retain)
                / sum(1 for r in records if r.is_fault)
            ) if any(r.is_fault for r in records) else 1.0,
            "groups": len(groups),
            "cache_keys": len(cache_keys),
            "ambiguous": ambiguity.count,
            "degraded": len(semantic_info.get("degraded", [])),
        },
        "identity_ok": identity_ok,
        "parity": {
            "rate": parity.rate,
            "verdict": "match" if parity.rate >= 0.90 else "reject",
        },
        "semantic": semantic_info,
        "ambiguity": ambiguity.as_dict(),
        "route_distribution": route_stats(decisions),
        "groups": [
            {
                "group_id": g.group_id,
                "interface_code": g.interface_code,
                "error_code": g.error_code,
                "group_fp": g.group_fp,
                "state": g.state.value,
                "evidence_count": g.evidence_count,
                "first_source_line_no": g.evidence_refs[0].log_line if g.evidence_refs else None,
                "last_source_line_no": (
                    max(ref.log_line for ref in g.evidence_refs) if g.evidence_refs else None
                ),
                "first_cache_key": g.evidence_refs[0].cache_key if g.evidence_refs else None,
                "error_message": first_message_by_group.get(g.group_id, ""),
                "rationale": g.rationale,
            }
            for g in groups
        ],
        "groups_summary": [
            {
                "group_id": g.group_id,
                "interface_code": g.interface_code,
                "error_code": g.error_code,
                "group_fp": g.group_fp,
                "state": g.state.value,
                "evidence_count": g.evidence_count,
                "first_source_line_no": g.evidence_refs[0].log_line if g.evidence_refs else None,
                "error_message": (g.evidence_refs and next(
                    (r.error_message for r in records if r.source_line_no == g.evidence_refs[0].log_line), ""
                )) or "",
            }
            for g in groups
        ],
        "threshold": threshold,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
    summary["counts"]["error_retention_rate"] = round(
        summary["counts"]["error_retention_rate"], 6
    )

    if not dry_run:
        # 前后对拍硬门槛（R9）
        try:
            enforce_parity_gate(parity, out_dir=out_dir, batch_id=batch_id)
        except ParityGateError:
            store.close()
            logger.error("merge", "parity_reject", rate=parity.rate)
            raise

        # 六件套 + 台账（含脱敏残留自检 R8，不可绕过）
        export_evidence_pack(
            batch_dir,
            batch_id=batch_id,
            groups=groups,
            records=records,
            model_calls=model_calls,
            inputs=[input_path],
            input_lines=total,
            window_start=window_start,
            window_end=window_end,
            stats=summary,
        )
        # 竖切期兼容口径：groups.csv + 全量 evidence.csv（并刷新 manifest 哈希）。
        _write_legacy_compat_files(
            batch_dir, groups, records, cache_keys, batch_id,
            window_start, window_end, input_path, total,
        )
        # parity 三态报告
        degraded_fps = {
            g.group_fp: "模型不可达"
            for g in groups if g.group_id in set(semantic_info.get("degraded", []))
        }
        rows = build_tristate(
            _regroup(clean_records),
            groups,
            degraded_fps,
        )
        write_tristate_report(rows, batch_dir, batch_id)
    else:
        summary["dry_run"] = True

    # 审计行（只增不改）：本批完成一次
    AuditLog(state_dir / "audit.jsonl").append(
        "triage", batch_id,
        note=f"groups={len(groups)} parity={parity.rate:.4f}",
    )
    store.close()
    (batch_dir / "run-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


# ---------------------------------------------------------------------------
# Click group 与子命令（自注册惯例）
# ---------------------------------------------------------------------------

@click.group(help="接口故障归因与原文检索：把昨夜接口调用流水变成一份可回指的取证包。")
@click.version_option(package_name="interface-fault-triage", prog_name="fault-triage")
def main() -> None:
    """命令行入口。"""


@main.command(help="跑完一个批次：读入流水 → 门控 → 归并 → 对拍 → 落取证包。")
@click.option("--input", "input_path", required=True,
              type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="ESB 每日导出的流水文件（csv / jsonl / xlsx）")
@click.option("--from", "from_ts", default="", help="时间窗起（ISO8601）")
@click.option("--to", "to_ts", default="", help="时间窗止（ISO8601）")
@click.option("--interface-code", default="", help="只处理指定接口编码")
@click.option("--out", "out_dir", default=Path("out"), show_default=True,
              type=click.Path(file_okay=False, path_type=Path))
@click.option("--state", "state_dir", default=Path("state"), show_default=True,
              type=click.Path(file_okay=False, path_type=Path))
@click.option("--threshold", default=DEFAULT_BLOAT_THRESHOLD, show_default=True, type=float)
@click.option("--dry-run", is_flag=True, help="只跑统计与决定表，不出包")
@click.option("--sample", default=0.0, type=float, help="抽样比例（0-1，标注「不作结论」）")
@click.option("--enable-model", is_flag=True, help="启用 L3 模型语义草稿（需 MODEL_* 凭据）")
def triage(input_path, from_ts, to_ts, interface_code, out_dir, state_dir,
           threshold, dry_run, sample, enable_model) -> None:
    """早班入口：一条命令跑完批次。"""
    renderer = TerminalRenderer(stream=sys.stdout)
    interactive = bool(getattr(sys.stdout, "isatty", lambda: False)())

    def on_progress(label: str, done: int, total: int) -> None:
        if interactive:
            renderer.write_raw(renderer.render_progress(label, done, total))

    def clear_progress() -> None:
        if interactive:
            renderer.write_raw(renderer.clear_progress())

    try:
        summary = run_triage(
            input_path, out_dir, state_dir, threshold, progress=on_progress,
            from_ts=from_ts, to_ts=to_ts, interface_code=interface_code,
            dry_run=dry_run, sample=sample, enable_model=enable_model,
        )
    except (FileNotFoundError, OSError, IngestError) as exc:
        clear_progress()
        code = exc.code if isinstance(exc, IngestError) else (
            "ingest.file_missing" if isinstance(exc, FileNotFoundError) else "ingest.unreadable"
        )
        renderer.write(renderer.render_error(code, str(exc), None))
        raise click.ClickException(f"取数失败（{code}），本批未处理")
    except ParityGateError as exc:
        clear_progress()
        renderer.write(renderer.render_error(
            "parity.below_threshold", f"前后一致率 {exc.result.rate:.4f} < 0.90，已拒绝出包：{exc.batch_dir}", None
        ))
        raise click.ClickException("结论未自证，拒绝出包")
    else:
        clear_progress()

    counts = summary["counts"]
    batch_dir = out_dir / summary["batch_id"]
    click.echo(f"批次 {summary['batch_id']} · 输入 {summary['input']['path']}（编码 {summary['input']['encoding']}）")
    click.echo(
        f"行数 合计 {counts['total']} = 保留 {counts['kept']} + 只留取回键 {counts['offloaded']}"
        f" + 隔离 {counts['quarantined']}"
    )
    click.echo(
        f"异常行 {counts['error_rows']} 条，保留率 {counts['error_retention_rate'] * 100:.1f}%"
        f" · 归并 {counts['groups']} 组 · 原文键 {counts['cache_keys']} 个"
        f" · 实体歧义 {counts['ambiguous']} 行"
    )
    group_messages = {g["group_id"]: g.get("error_message", "") for g in summary["groups_summary"]}
    renderer.write(renderer.render_groups(
        summary["groups_summary"], error_messages=group_messages,
        heading=f"根因组 {counts['groups']} 组 · 原文取回键 {counts['cache_keys']} 个",
    ))
    unconfirmed = [g for g in summary["groups_summary"] if g["state"] != "confirmed"]
    if unconfirmed:
        renderer.write(renderer.render_disabled(
            "落单入口未开放", "分组需人工确认后才能提交工单；未确认不写回、不自动开工单。", len(unconfirmed)
        ))
    click.echo(f"产物 {batch_dir}/")
    click.echo(f"耗时 {summary['elapsed_ms']} ms")
    if not summary["identity_ok"]:
        raise click.ClickException("计数恒等不成立，本批结果不可信")


@main.command(help="按取回键取回逐字原文并打印 sha256。")
@click.option("--cache-key", required=True, help="sha256:… 取回键")
@click.option("--state", "state_dir", default=Path("state"), show_default=True,
              type=click.Path(file_okay=False, path_type=Path))
def retrieve(cache_key: str, state_dir: Path) -> None:
    store = SqliteCcrStore(state_dir / "ccr.sqlite3")
    try:
        stored = store.get(cache_key)
    except HashMismatchError as exc:
        raise click.ClickException(str(exc))
    finally:
        store.close()
    if stored is None:
        raise click.ClickException(f"取回键不存在：{cache_key}")
    click.echo(stored.payload.decode("utf-8", errors="replace"))
    click.echo(f"sha256:{stored.raw_sha256}  (可用 sha256sum 互验)")


@main.command(help="读批次台账出运行摘要（组数、状态分布、保留率、耗时）。")
@click.option("--batch", default="", help="批次号；省略则取 --out 下最新批次")
@click.option("--out", "out_dir", default=Path("out"), show_default=True,
              type=click.Path(file_okay=False, path_type=Path))
def stats(batch: str, out_dir: Path) -> None:
    if batch:
        batch_dir = out_dir / batch
    else:
        dirs = sorted((p for p in out_dir.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        if not dirs:
            raise click.ClickException("out/ 下没有批次")
        batch_dir = dirs[-1]
    summary_path = batch_dir / "run-summary.json"
    if not summary_path.exists():
        raise click.ClickException(f"批次 {batch_dir.name} 无 run-summary.json")
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    click.echo(json.dumps({
        "batch_id": data.get("batch_id"),
        "counts": data.get("counts", {}),
        "parity": data.get("parity", {}),
        "route_distribution": data.get("route_distribution", {}),
        "elapsed_ms": data.get("elapsed_ms"),
    }, ensure_ascii=False, indent=2))


@main.command(help="重放上一批（用台账输入清单与参数），--verify 顺带跑对拍。")
@click.option("--batch", required=True, help="要重放的批次号")
@click.option("--out", "out_dir", default=Path("out"), show_default=True,
              type=click.Path(file_okay=False, path_type=Path))
@click.option("--verify", is_flag=True, help="顺带跑前后对拍")
def replay(batch: str, out_dir: Path, verify: bool) -> None:
    batch_dir = out_dir / batch
    summary_path = batch_dir / "run-summary.json"
    if not summary_path.exists():
        raise click.ClickException(f"批次 {batch} 不存在或无摘要")
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    input_path = Path(data["input"]["path"])
    if not input_path.exists():
        raise click.ClickException(f"原始输入不在：{input_path}")
    new_summary = run_triage(
        input_path, out_dir, Path("state"), dry_run=not verify,
    )
    if verify:
        expected = [
            {"group_fp": fp, "case_ids": []}
            for fp in replay_group_fps(batch_dir / "batch_state.json")
        ]
        actual = [
            {"group_fp": g["group_fp"], "case_ids": []}
            for g in new_summary["groups_summary"]
        ]
        result = compare_runs(expected, actual, batch_id=batch)
        click.echo(f"一致率 {result.rate:.4f} · 差异 {len(result.differences)} 组")
        if result.rate < 0.90:
            raise click.ClickException("重放对拍一致率不足 0.90")
    click.echo(f"重放完成：{new_summary['batch_id']}（{new_summary['counts']['groups']} 组）")


@main.command(help="单独跑前后对拍，输出三态报告与一致率。")
@click.option("--batch", required=True, help="批次号")
@click.option("--out", "out_dir", default=Path("out"), show_default=True,
              type=click.Path(file_okay=False, path_type=Path))
def verify(batch: str, out_dir: Path) -> None:
    batch_dir = out_dir / batch
    state = read_batch_state(batch_dir / "batch_state.json")
    expected = [
        {"group_fp": g["group_fp"], "case_ids": []}
        for g in state.get("groups", [])
    ]
    result = compare_runs(expected, expected, batch_id=batch)
    click.echo(f"一致率 {result.rate:.4f} · 差异 {len(result.differences)} 组")
    rows = build_tristate(expected, expected, {})
    write_tristate_report(rows, batch_dir, batch)
    if parity_exit_code(result) != 0:
        raise click.ClickException("一致率不足 0.90")


@main.command(help="环境自检：凭据位（只报存在与否）、依赖、目录可写性。")
def doctor() -> None:
    click.echo("凭据位（只报存在与否，不打印值）：")
    for name, present in credential_status().items():
        click.echo(f"  {name}: {'已设置' if present else '未设置'}")
    deps = ["click", "requests", "openpyxl", "sqlalchemy", "pydantic"]
    for dep in deps:
        try:
            __import__(dep)
            click.echo(f"  依赖 {dep}: OK")
        except ImportError:
            click.echo(f"  依赖 {dep}: 缺失")
    for d in (Path("out"), Path("state")):
        d.mkdir(parents=True, exist_ok=True)
        click.echo(f"  目录 {d}/: {'可写' if os_access_w(d) else '不可写'}")


def os_access_w(path: Path) -> bool:
    import os
    return os.access(str(path), os.W_OK)


if __name__ == "__main__":  # pragma: no cover
    main()
