"""统一错误码表：可分辨、可观测、可复核。

八类取数错误（任务 38）+ 门控 / 模型 / 对拍 / 出站错误。每个码带中文说明
与处置建议，供 error-codes.json、终端提示与 README「错误与降级」表共用。
凭据明文不得进入任何 message（用 config.redact 兜底）。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["ErrorSpec", "ERROR_CATALOG", "error_info", "all_codes", "IngestError"]


@dataclass(frozen=True)
class ErrorSpec:
    code: str
    zh: str
    suggestion: str          # 排查顺序 / 处置建议
    batch_fatal: bool        # 整批失败（不产六件套）还是部分成功可继续


ERROR_CATALOG: dict[str, ErrorSpec] = {
    # 取数八类
    "ingest.connect_failed": ErrorSpec(
        "ingest.connect_failed", "数据源连不上",
        "①确认主机与端口可达 ②检查网络/白名单 ③核对 DSN 或基址", True),
    "ingest.auth_failed": ErrorSpec(
        "ingest.auth_failed", "鉴权失败（401/口令错）",
        "①确认凭据位已设置且未过期 ②核对 token/账号 ③联系管理员续期", True),
    "ingest.view_missing": ErrorSpec(
        "ingest.view_missing", "只读视图/对象不存在",
        "①核对视图名 ②确认只读账号可见该 schema ③联系 HIS 侧确认改名", True),
    "ingest.missing_column": ErrorSpec(
        "ingest.missing_column", "缺少必需列",
        "①核对列名映射表 ②确认导出模板未改列 ③可降级为部分成功并记缺失列清单", False),
    "ingest.encoding_error": ErrorSpec(
        "ingest.encoding_error", "编码不可解",
        "①确认文件编码在级联表内（utf-8/gb18030） ②检查截断字节 ③坏行进 quarantine", True),
    "ingest.timeout": ErrorSpec(
        "ingest.timeout", "取数超时",
        "①增大超时 ②确认数据源未过载 ③缩小时间窗分批取", True),
    "ingest.partial": ErrorSpec(
        "ingest.partial", "部分成功（body 带 errors[]）",
        "①查看错误清单 ②确认哪些子段缺失 ③补齐后重跑，勿当完整数据用", False),
    "ingest.permission_denied": ErrorSpec(
        "ingest.permission_denied", "无 SELECT 权限",
        "①联系 DBA 授予只读视图 SELECT ②确认用的是只读账号", True),
    # 文件投递分支细分
    "ingest.file_missing": ErrorSpec(
        "ingest.file_missing", "输入文件不存在",
        "①核对 --input 路径 ②确认共享盘已挂载", True),
    "ingest.unreadable": ErrorSpec(
        "ingest.unreadable", "输入文件读不出",
        "①检查文件权限 ②确认未被占用", True),
    # 门控 / 对拍 / 模型 / 出站
    "gate.degraded": ErrorSpec(
        "gate.degraded", "估算异常已降级为保留",
        "①看 run-summary 的 degraded 计数 ②核对异常估算器日志", False),
    "parity.below_threshold": ErrorSpec(
        "parity.below_threshold", "前后一致率不足 0.90",
        "①看 failed-parity.json 差异组 ②排查非确定性来源 ③修复后重跑", True),
    "model.unreachable": ErrorSpec(
        "model.unreachable", "模型服务不可达（已退回确定性归并）",
        "①确认 MODEL_* 凭据 ②确认端点可达 ③该组已标待人工归并，不阻塞出包", False),
    "itsm.receipt_mismatch": ErrorSpec(
        "itsm.receipt_mismatch", "ITSM 回执字段不符",
        "①核对回执 schema ②确认 incident_no/state/accepted_at 齐全 ③已置 pending_writeback", False),
    "export.residual_sensitive": ErrorSpec(
        "export.residual_sensitive", "出包残留敏感字段",
        "①看自检命中的文件与行号 ②补脱敏规则 ③修复前不产包", True),
}


class IngestError(RuntimeError):
    """带可分辨错误码的取数异常。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        spec = ERROR_CATALOG.get(code)
        zh = spec.zh if spec else code
        msg = f"[{code}] {zh}"
        if detail:
            msg += f"：{detail}"
        super().__init__(msg)


def error_info(code: str) -> ErrorSpec:
    return ERROR_CATALOG[code]


def all_codes() -> dict[str, dict[str, str | bool]]:
    return {
        code: {"zh": s.zh, "suggestion": s.suggestion, "batch_fatal": s.batch_fatal}
        for code, s in ERROR_CATALOG.items()
    }
