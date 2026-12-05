"""取数形态 ③：厂商 ESB 正式接口 ``GET /api/v1/call-logs``。

鉴权：``Authorization: Bearer $ESB_TOKEN``，基址 ``$ESB_BASE_URL``；凭据走
:mod:`fault_triage.config`，不落盘、不进日志。

四种现场坑逐一处理：

- **401** → ``ingest.auth_failed``（退避重试后仍失败就整批失败）；
- **超时** → ``ingest.timeout``（可分辨，不与连不上混为一谈）；
- **分页漏页** → 按返回条数 + body 总数双重判定，页数与总条数记入元数据，
  缺口显式标 ``partial`` 而不是悄悄当完整数据；
- **200 但 body 带 errors[]** → 部分成功，`partial=True` 且带错误清单。

测试用本地替身（monkeypatch requests / 本机 HTTP server），产品代码不绑定替身。
"""

from __future__ import annotations

import json
import time
from typing import Any, Sequence

import requests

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

__all__ = ["HttpApiAdapter", "fetch_http_api"]

_ROW_KEYS = ("data", "records", "items", "rows", "logs", "call_logs")
_TOTAL_KEYS = ("total", "total_count", "totalCount", "record_count")
_NEXT_KEYS = ("next_page", "nextPage", "next")


def _safe_detail(message: str) -> str:
    return config.redact(str(message))[:300]


class HttpApiAdapter:
    """REST adapter，遵守 ``fetch(window, interface_code)`` 协议。"""

    adapter = "http_api"
    source_kind = "http_api"

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        *,
        page_size: int = 100,
        timeout: float = 30.0,
        max_pages: int = 1000,
        retries: int = 2,
        session: Any | None = None,
    ) -> None:
        self._base_url = base_url
        self._token = token
        self.page_size = page_size
        self.timeout = timeout
        self.max_pages = max_pages
        self.retries = retries
        self.session = session or requests
        self.last_meta: dict[str, Any] = {}

    def _credentials(self) -> tuple[str, str]:
        base = self._base_url
        token = self._token
        if base is None:
            try:
                base = config.get("ESB_BASE_URL", command="ingest-http")
            except config.ConfigError as exc:
                raise IngestError("ingest.connect_failed", _safe_detail(exc)) from exc
        if token is None:
            try:
                token = config.get("ESB_TOKEN", command="ingest-http")
            except config.ConfigError as exc:
                raise IngestError("ingest.auth_failed", _safe_detail(exc)) from exc
        return base.rstrip("/"), token

    def _get(self, url: str, params: dict[str, Any], token: str) -> Any:
        """单次 GET：分类 401 / 403 / 超时 / 连接失败。"""
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        try:
            response = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
        except requests.Timeout as exc:
            raise IngestError("ingest.timeout", _safe_detail(exc)) from exc
        except requests.RequestException as exc:
            raise IngestError("ingest.connect_failed", _safe_detail(exc)) from exc
        status = getattr(response, "status_code", 0)
        if status == 401:
            raise IngestError("ingest.auth_failed", "ESB 返回 401，token 失效或未设置")
        if status == 403:
            raise IngestError("ingest.permission_denied", "ESB 返回 403，无查询权限")
        if status != 200:
            raise IngestError("ingest.connect_failed", f"ESB 返回 HTTP {status}")
        return response

    @staticmethod
    def _extract(response: Any) -> tuple[list[dict[str, Any]], int | None, list[str], int | None]:
        try:
            body = response.json()
        except (ValueError, AttributeError) as exc:
            raise IngestError("ingest.connect_failed", f"响应体不是合法 JSON：{exc}") from exc
        if not isinstance(body, dict):
            raise IngestError("ingest.connect_failed", "响应体不是 JSON 对象")
        rows: list[dict[str, Any]] = []
        for key in _ROW_KEYS:
            candidate = body.get(key)
            if isinstance(candidate, list):
                rows = [r for r in candidate if isinstance(r, dict)]
                break
        if not rows and isinstance(body.get("results"), list):
            rows = [r for r in body["results"] if isinstance(r, dict)]

        total: int | None = None
        for key in _TOTAL_KEYS:
            value = body.get(key)
            if isinstance(value, int) and value >= 0:
                total = value
                break
            if isinstance(value, str) and value.isdigit():
                total = int(value)
                break

        errors = body.get("errors") or []
        if isinstance(errors, str):
            errors = [errors]
        errors = [str(e) for e in errors if e]

        next_page: int | None = None
        for key in _NEXT_KEYS:
            value = body.get(key)
            if isinstance(value, int) and value > 0:
                next_page = value
                break
            if isinstance(value, str) and value.isdigit():
                next_page = int(value)
                break
        return rows, total, errors, next_page

    def _request_with_retry(
        self, url: str, params: dict[str, Any], token: str
    ) -> tuple[list[dict[str, Any]], int | None, list[str], int | None]:
        attempt = 0
        while True:
            try:
                return self._extract(self._get(url, params, token))
            except IngestError as exc:
                retryable = exc.code in ("ingest.auth_failed", "ingest.timeout")
                if not retryable or attempt >= self.retries:
                    raise
                attempt += 1
                time.sleep(min(0.05 * (2 ** (attempt - 1)), 0.2))

    @staticmethod
    def _row_fingerprint(row: dict[str, Any]) -> str:
        return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)

    def fetch_with_result(
        self, window: TimeWindow, interface_code: str = ""
    ) -> IngestResult:
        base_url, token = self._credentials()
        url = f"{base_url}/api/v1/call-logs"
        result = IngestResult(
            encoding="utf-8", adapter=self.adapter, source_kind=self.source_kind
        )
        meta: dict[str, Any] = {
            "pages_fetched": 0,
            "total_reported": None,
            "records_seen": 0,
            "gaps": [],
            "url_path": "/api/v1/call-logs",
        }
        seen: set[str] = set()
        page = 1
        while page <= self.max_pages:
            params: dict[str, Any] = {
                "from": window.start,
                "to": window.end,
                "interface_code": interface_code,
                "page": page,
                "page_size": self.page_size,
            }
            rows, total, errors, next_page = self._request_with_retry(url, params, token)
            meta["pages_fetched"] += 1
            if total is not None:
                meta["total_reported"] = total
            if errors:
                result.partial = True
                result.errors.extend(errors)
            if not rows:
                if total is not None and result.total < total:
                    meta["gaps"].append(f"page {page} 空但总数 {total} 未满足")
                break

            fingerprints = [self._row_fingerprint(row) for row in rows]
            if fingerprints and all(fp in seen for fp in fingerprints):
                meta["gaps"].append(f"page {page} 与已取页重复（游标未推进）")
                break
            seen.update(fingerprints)

            for row in rows:
                result.total += 1
                decoded = {k: v for k, v in row.items()}
                semantic, _ = semantic_from_mapping(decoded, {})
                raw_text = json.dumps(
                    decoded, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":")
                )
                try:
                    result.records.append(
                        build_flow_record(
                            semantic,
                            source_line_no=result.total,
                            source_byte_offset=0,
                            source_kind=self.source_kind,
                            adapter=self.adapter,
                            raw_text=raw_text,
                        )
                    )
                except ValueError as exc:
                    result.quarantined.append(
                        QuarantinedRow(result.total, f"field_value_invalid: {exc}", raw_text)
                    )

            meta["records_seen"] = result.total
            if total is not None:
                if result.total >= total:
                    break
            elif len(rows) < self.page_size:
                break
            page = next_page if next_page is not None else page + 1

        # 漏页防护：总数已知却没取满，或翻页中途出现空页/重复页，都显式标部分成功。
        if meta["total_reported"] is not None and result.total < meta["total_reported"]:
            result.partial = True
            gap = f"missing_pages: Reported {meta['total_reported']}, got {result.total}"
            if gap not in result.errors:
                result.errors.append(gap)
        if meta["gaps"]:
            result.partial = True
            result.errors.extend(meta["gaps"])

        meta["records_seen"] = result.total
        meta["partial"] = result.partial
        result.meta = meta
        self.last_meta = meta
        return result

    def fetch(self, window: TimeWindow, interface_code: str = "") -> Sequence[FlowRecord]:
        return self.fetch_with_result(window, interface_code).records


def fetch_http_api(
    window: TimeWindow, interface_code: str = "", **kwargs: Any
) -> Sequence[FlowRecord]:
    """便捷入口：用环境变量凭据读一遍正式接口。"""
    return HttpApiAdapter(**kwargs).fetch(window, interface_code)
