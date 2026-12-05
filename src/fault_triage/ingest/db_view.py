"""取数形态 ②：HIS 侧只读 SQL 视图 ``esb_call_log``。

用 SQLAlchemy core 建只读连接，凭据来自 ``ESB_DB_DSN`` / ``ESB_DB_USER`` /
``ESB_DB_PASSWORD``（不落盘、不进日志）。游标分批流式读取，按结果序号兜底
记录 ``source_line_no``。

五类现场失败各自可分辨，且**绝不返回空集冒充成功**（规则 R6）：

- 连不上 → ``ingest.connect_failed``
- 视图改名 / 对象不存在 → ``ingest.view_missing``
- 无 SELECT 权限 → ``ingest.permission_denied``
- 字符集非 UTF-8 → ``ingest.encoding_error``
- 查询超时 → ``ingest.timeout``
- CLOB 截断（数据不完整）→ ``ingest.partial``（部分成功，仍按错误码表处置）
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterator, Sequence

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from .. import config
from ..errors import IngestError
from ..models import FlowRecord, QuarantinedRow
from .base import (
    Adapter,
    IngestResult,
    TimeWindow,
    build_flow_record,
    semantic_from_mapping,
)

__all__ = ["DbViewAdapter", "classify_db_error", "fetch_db_view"]

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff]*$")


def _check_identifier(name: str) -> str:
    """视图名 / 列名来自配置，仍做标识符校验，避免拼进 SQL 造成注入。"""
    if not _IDENTIFIER_RE.match(name or ""):
        raise IngestError("ingest.view_missing", f"非法视图或列名：{name!r}")
    return name


def _safe_detail(message: str) -> str:
    """错误详情只留可读文本，凭据明文用 config.redact 兜底抹掉。"""
    return config.redact(str(message))[:300]


def classify_db_error(exc: BaseException) -> IngestError:
    """把底层 DB 异常翻成带可分辨错误码的 :class:`IngestError`。"""
    message = str(exc).lower()
    if isinstance(exc, UnicodeDecodeError) or any(
        key in message
        for key in ("charset", "codec", "decode", "character set", "illegal mix of collations")
    ):
        return IngestError("ingest.encoding_error", _safe_detail(message))
    if "clob" in message or "truncat" in message or "string data, right truncation" in message:
        return IngestError("ingest.partial", _safe_detail(message))
    if any(
        key in message
        for key in (
            "permission denied", "access denied", "select command denied",
            "not authorized", "authorization", "insufficient privilege",
            "select privilege", "is prohibited", "prohibited",
        )
    ):
        return IngestError("ingest.permission_denied", _safe_detail(message))
    if isinstance(exc, config.ConfigError):
        return IngestError("ingest.connect_failed", _safe_detail(message))
    if any(
        key in message
        for key in (
            "no such table", "no such view", "does not exist", "unknown table",
            "invalid view name", "table or view does not exist", "undefined table",
        )
    ):
        return IngestError("ingest.view_missing", _safe_detail(message))
    if any(key in message for key in ("timeout", "timed out", "query canceled")):
        return IngestError("ingest.timeout", _safe_detail(message))
    if isinstance(exc, (SQLAlchemyError, OSError)) or "connect" in message:
        return IngestError("ingest.connect_failed", _safe_detail(message))
    return IngestError("ingest.connect_failed", _safe_detail(message))


class DbViewAdapter:
    """只读视图 adapter，遵守 ``fetch(window, interface_code)`` 协议。"""

    adapter = "db_view"
    source_kind = "db_view"

    def __init__(
        self,
        view: str = "esb_call_log",
        *,
        dsn: str | None = None,
        user: str | None = None,
        password: str | None = None,
        ts_column: str = "ts",
        interface_column: str = "interface_code",
        timeout: float = 30.0,
        max_text_chars: int = 4000,
        engine_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.view = _check_identifier(view)
        self.ts_column = _check_identifier(ts_column)
        self.interface_column = _check_identifier(interface_column)
        self._dsn = dsn
        self._user = user
        self._password = password
        self.timeout = timeout
        self.max_text_chars = max_text_chars
        self._engine_factory = engine_factory or create_engine

    def _credentials(self) -> tuple[str, str, str]:
        """DSN 必需；账号 / 口令按凭据位读取，缺失时不静默造值。"""
        try:
            dsn = self._dsn or config.get("ESB_DB_DSN", command="db-view")
        except config.ConfigError as exc:
            raise classify_db_error(exc) from exc
        user = self._user
        password = self._password
        if user is None and config.is_configured("ESB_DB_USER"):
            user = config.get("ESB_DB_USER", command="db-view")
        if password is None and config.is_configured("ESB_DB_PASSWORD"):
            password = config.get("ESB_DB_PASSWORD", command="db-view")
        return dsn, user or "", password or ""

    def _statement(self, window: TimeWindow, interface_code: str):
        params: dict[str, str] = {}
        clauses: list[str] = []
        if window.start:
            clauses.append(f"{self.ts_column} >= :from_ts")
            params["from_ts"] = window.start
        if window.end:
            clauses.append(f"{self.ts_column} <= :to_ts")
            params["to_ts"] = window.end
        if interface_code:
            clauses.append(f"{self.interface_column} = :interface_code")
            params["interface_code"] = interface_code
        sql = f"SELECT * FROM {self.view}"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += f" ORDER BY {self.ts_column}"
        return text(sql), params

    def _iter_rows(
        self, dsn: str, statement: Any, params: dict[str, str]
    ) -> Iterator[dict[str, Any]]:
        """流式游标：分批取，避免一次性拉爆内存。"""
        engine = self._engine_factory(dsn)
        try:
            with engine.connect() as conn:
                result = conn.execution_options(stream_results=True).execute(statement, params)
                columns = list(result.keys())
                for row in result:
                    yield dict(zip(columns, row))
        finally:
            dispose = getattr(engine, "dispose", None)
            if callable(dispose):
                dispose()

    def _decode_cell(self, name: str, value: Any) -> Any:
        if isinstance(value, bytes):
            try:
                return value.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise IngestError("ingest.encoding_error", f"列 {name} 非 UTF-8") from exc
        if isinstance(value, str) and self.max_text_chars and len(value) >= self.max_text_chars:
            # 现场 CLOB 被视图截断时，文本恰好顶到上限；按「部分成功」显式标记。
            raise IngestError(
                "ingest.partial", f"列 {name} 疑似 CLOB 截断（≥{self.max_text_chars} 字符）"
            )
        return value

    def _rows(self, window: TimeWindow, interface_code: str) -> Iterator[dict[str, Any]]:
        dsn, _, _ = self._credentials()
        statement, params = self._statement(window, interface_code)
        try:
            yield from self._iter_rows(dsn, statement, params)
        except IngestError:
            raise
        except Exception as exc:  # DBAPI / 驱动异常统一分类（不吞 GeneratorExit）
            raise classify_db_error(exc) from exc

    def fetch_with_result(
        self, window: TimeWindow, interface_code: str = ""
    ) -> IngestResult:
        """返回带元信息的 IngestResult（`fetch` 只返回记录序列）。"""
        result = IngestResult(
            encoding="utf-8", adapter=self.adapter, source_kind=self.source_kind
        )
        for index, raw_row in enumerate(self._rows(window, interface_code), start=1):
            result.total += 1
            row = {k: self._decode_cell(k, v) for k, v in raw_row.items()}
            semantic, _ = semantic_from_mapping(row, {})
            raw_text = json.dumps(
                row, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":")
            )
            try:
                result.records.append(
                    build_flow_record(
                        semantic,
                        source_line_no=index,
                        source_byte_offset=0,
                        source_kind=self.source_kind,
                        adapter=self.adapter,
                        raw_text=raw_text,
                    )
                )
            except ValueError as exc:
                result.quarantined.append(
                    # 视图行没有物理文件行号，用结果序号兜底（任务 35 S3）
                    QuarantinedRow(index, f"field_value_invalid: {exc}", raw_text)
                )
        return result

    def fetch(self, window: TimeWindow, interface_code: str = "") -> Sequence[FlowRecord]:
        return self.fetch_with_result(window, interface_code).records


def fetch_db_view(
    window: TimeWindow,
    interface_code: str = "",
    **kwargs: Any,
) -> Sequence[FlowRecord]:
    """便捷入口：用环境变量凭据读一遍视图。"""
    return DbViewAdapter(**kwargs).fetch(window, interface_code)
