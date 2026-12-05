"""可观测性底座：结构化日志（每行一个 JSON）+ 运行摘要辅助。

阶段取值固定（任务 51）：ingest / route / estimate / gate / merge / model /
export / outbound。每行写 ``ts / level / stage / event / 关键字段``；落盘前
用 :func:`config.redact` 抹掉凭据明文（任务 51 S5 / 任务 4）。

本模块是纯底座：文件写路径、阶段枚举、脱敏在一次调用中完成，业务模块只调
``log(...)`，不自己拼 JSON。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import redact

__all__ = ["STAGES", "JsonLogger", "new_run_summary", "VALID_LEVELS"]

STAGES = ("ingest", "route", "estimate", "gate", "merge", "model", "export", "outbound")
VALID_LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")

_WRITE_LOCK = threading.Lock()


class JsonLogger:
    """结构化日志器：每行一个可 ``json.loads`` 的 JSON 对象。

    ``path=None`` 时只持有内存记录（测试用）；给路径时追加写文件。
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.records: list[dict[str, Any]] = []
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(
        self,
        level: str,
        stage: str,
        event: str,
        **fields: Any,
    ) -> dict[str, Any]:
        if stage not in STAGES:
            raise ValueError(f"非法阶段 {stage!r}；合法取值：{', '.join(STAGES)}")
        if level not in VALID_LEVELS:
            raise ValueError(f"非法级别 {level!r}；合法取值：{', '.join(VALID_LEVELS)}")
        record: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "level": level,
            "stage": stage,
            "event": event,
        }
        record.update(fields)
        # 脱敏：先序列化再 redact，处理嵌套值里的明文（任务 4/51）。
        safe = json.loads(redact(json.dumps(record, ensure_ascii=False, default=str)))
        self.records.append(safe)
        if self.path is not None:
            line = json.dumps(safe, ensure_ascii=False) + "\n"
            with _WRITE_LOCK:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
        return safe

    def info(self, stage: str, event: str, **fields: Any) -> dict[str, Any]:
        return self.log("INFO", stage, event, **fields)

    def warn(self, stage: str, event: str, **fields: Any) -> dict[str, Any]:
        return self.log("WARN", stage, event, **fields)

    def error(self, stage: str, event: str, **fields: Any) -> dict[str, Any]:
        return self.log("ERROR", stage, event, **fields)

    def dump(self) -> str:
        return "\n".join(json.dumps(r, ensure_ascii=False) for r in self.records)


def new_run_summary(batch_id: str) -> dict[str, Any]:
    """运行摘要骨架：各阶段与计数由业务层填，凭据字段永不入内。"""
    return {
        "batch_id": batch_id,
        "counts": {},
        "stages": {stage: {"elapsed_ms": 0} for stage in STAGES},
        "model_calls": 0,
    }
