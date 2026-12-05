"""批次台账：manifest.json / batch_state.json / 只增不改审计行 / replay。

状态真源在本机：SQLite 原文库 + 本模块的批次台账。台账让下一批能接续、
能 replay，也让「这批跑了什么」可回查。审计行只增不改——同一批次重跑后
历史迁移记录仍在，这是「判得对 / 写没写」的可查证据。

本模块不依赖任何业务模块，避免与出站 / 导出形成循环引用。
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "TOOL_VERSION",
    "sha256_file",
    "utc_now",
    "write_manifest",
    "write_batch_state",
    "read_batch_state",
    "group_state_dict",
    "AuditLog",
    "replay_entries",
    "replay_group_fps",
    "replay_compare",
]

#: 工具版本：写进 manifest，供事后核对产物是哪一版逻辑生成的。
TOOL_VERSION = "0.1.0"


def utc_now() -> str:
    """UTC ISO8601 时间戳（秒精度，Z 结尾）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256_file(path: str | Path) -> str:
    """文件指纹：人工可用 ``sha256sum <path>`` 复算。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def write_manifest(
    batch_dir: str | Path,
    *,
    batch_id: str,
    window_start: str = "",
    window_end: str = "",
    input_files: Sequence[str | Path] = (),
    input_lines: int = 0,
    artifact_files: Sequence[str | Path] = (),
    tool_version: str = TOOL_VERSION,
    extra: Mapping[str, Any] | None = None,
) -> Path:
    """写 ``manifest.json``：批次号 / 时间窗 / 输入指纹 / 产物指纹 / 工具版本。

    ``input_files`` 与 ``artifact_files`` 都是实际路径；落盘只记文件名与
    sha256，产物清单不含 manifest 自身（否则自指无法校验）。
    """
    batch_dir = Path(batch_dir)
    batch_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "batch_id": batch_id,
        "window_start": window_start,
        "window_end": window_end,
        "generated_at": utc_now(),
        "inputs": [
            {"path": Path(p).name, "sha256": sha256_file(p)}
            for p in input_files
        ],
        "input_lines": int(input_lines),
        "artifacts": [
            {"name": Path(p).name, "sha256": sha256_file(p)}
            for p in artifact_files
        ],
        "tool_version": tool_version,
    }
    if extra:
        manifest.update(dict(extra))
    path = batch_dir / "manifest.json"
    _atomic_write_json(path, manifest)
    return path


def group_state_dict(group: Any) -> dict[str, Any]:
    """根因组 → batch_state.json 的一行（只取状态真源相关字段）。"""
    state = group.state
    if isinstance(state, Enum):
        state = state.value
    count = getattr(group, "evidence_count", None)
    if count is None:
        count = len(getattr(group, "evidence_refs", []) or [])
    return {
        "group_id": str(getattr(group, "group_id", "")),
        "group_fp": str(getattr(group, "group_fp", "")),
        "interface_code": str(getattr(group, "interface_code", "")),
        "error_code": str(getattr(group, "error_code", "")),
        "state": str(state),
        "idempotency_key": str(getattr(group, "idempotency_key", "") or ""),
        "incident_no": str(getattr(group, "incident_no", "") or ""),
        "evidence_count": int(count),
    }


def write_batch_state(
    path: str | Path,
    groups: Iterable[Any],
    *,
    batch_id: str = "",
    window_start: str = "",
    window_end: str = "",
) -> Path:
    """写 ``batch_state.json``：各组状态、幂等键与 incident_no。

    同批重跑整体覆写（状态真源），历史迁移由 ``AuditLog`` 只增记录。
    """
    path = Path(path)
    data = {
        "batch_id": batch_id,
        "window_start": window_start,
        "window_end": window_end,
        "updated_at": utc_now(),
        "groups": [group_state_dict(g) for g in groups],
    }
    _atomic_write_json(path, data)
    return path


def read_batch_state(path: str | Path) -> dict[str, Any]:
    """读 batch_state.json；文件不存在时返回合法的空台账。"""
    path = Path(path)
    if not path.is_file():
        return {"batch_id": "", "groups": []}
    return json.loads(path.read_text(encoding="utf-8"))


class AuditLog:
    """只增不改的审计行 JSONL。

    每次状态迁移、每次出站写单各一行，含 ``ts / action / object /
    from_state / to_state / note``。同一批次重跑只追加，历史行不回写。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def append(
        self,
        action: str,
        obj: str = "",
        *,
        from_state: str = "",
        to_state: str = "",
        note: str = "",
        **extra: Any,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "ts": utc_now(),
            "action": action,
            "object": str(obj),
            "from_state": str(from_state),
            "to_state": str(to_state),
            "note": str(note),
        }
        entry.update(extra)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        return entry

    def entries(self) -> list[dict[str, Any]]:
        """按写入顺序读回全部审计行；缺文件时为空列表。"""
        if not self.path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def __len__(self) -> int:
        return len(self.entries())


def _as_state_rows(source: Any) -> list[dict[str, Any]]:
    """把多种输入归一成 batch_state 的行集合。"""
    if isinstance(source, (str, Path)):
        data = read_batch_state(source)
        rows = data.get("groups", [])
    elif isinstance(source, Mapping):
        rows = source.get("groups", [])
    else:
        rows = [group_state_dict(g) for g in source]
    return [dict(r) for r in rows]


def replay_entries(source: Any) -> list[dict[str, Any]]:
    """replay：复现上一批的组集合（按 group_id 稳定排序）。

    ``source`` 可以是 batch_state.json 路径、已解析的台账 dict，或根因组
    序列。复现的是**组集合**而非完整证据正文，与 parity 的组集合口径一致。
    """
    return sorted(_as_state_rows(source), key=lambda r: str(r.get("group_id", "")))


def replay_group_fps(source: Any) -> list[str]:
    """复现的组指纹列表（parity 比较的最小单位）。"""
    return [str(r.get("group_fp", "")) for r in replay_entries(source)]


def replay_compare(expected: Any, actual: Any) -> dict[str, Any]:
    """replay 与 parity 的一致率口径：组集合一致率 + 差异清单。"""
    exp = replay_group_fps(expected)
    act = replay_group_fps(actual)
    exp_set, act_set = set(exp), set(act)
    union = exp_set | act_set
    rate = (len(exp_set & act_set) / len(union)) if union else 1.0
    return {
        "expected": exp,
        "actual": act,
        "rate": rate,
        "diff": {
            "missing": sorted(exp_set - act_set),
            "extra": sorted(act_set - exp_set),
        },
    }
