"""配置面：凭据位全部来自环境变量。

纪律（round 根 ``spec.md`` §6 / §11、``CLAUDE.md`` 执行期硬约束）：

- 凭据**不落盘、不进日志、不进导出包**；
- 缺凭据时给可读报错，写清「缺哪个变量、哪个子命令需要它」，退出码非 0；
- **不静默用默认值顶替**（有显式 ``default`` 的配置项除外，如超时秒数）。

业务层只通过本模块读凭据；``redact()`` 供日志与产物在落盘前抹掉明文。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

__all__ = [
    "CredentialSpec",
    "ConfigError",
    "CREDENTIALS",
    "get",
    "require",
    "is_configured",
    "status",
    "redact",
    "reset_cache",
]


@dataclass(frozen=True)
class CredentialSpec:
    """一个环境变量凭据位的规格。"""

    name: str
    purpose: str
    needed_by: tuple[str, ...]      # 哪些子命令/阶段需要它
    default: str | None = None      # 仅非敏感的运行参数才允许有默认值
    secret: bool = True             # 是否敏感（敏感项绝不写进日志/产物）


# 11 个凭据位（任务 4 steps S2）。默认值只给 MODEL_TIMEOUT_SECONDS 这类运行参数。
CREDENTIALS: dict[str, CredentialSpec] = {
    "ESB_BASE_URL": CredentialSpec(
        "ESB_BASE_URL", "厂商 ESB REST 基址", ("ingest-http", "triage"), secret=False
    ),
    "ESB_TOKEN": CredentialSpec(
        "ESB_TOKEN", "厂商 ESB Bearer token", ("ingest-http", "triage")
    ),
    "ESB_DB_DSN": CredentialSpec(
        "ESB_DB_DSN", "HIS 只读库连接串", ("db-view", "triage")
    ),
    "ESB_DB_USER": CredentialSpec(
        "ESB_DB_USER", "HIS 只读账号", ("db-view", "triage")
    ),
    "ESB_DB_PASSWORD": CredentialSpec(
        "ESB_DB_PASSWORD", "HIS 只读账号口令", ("db-view", "triage")
    ),
    "ITSM_BASE_URL": CredentialSpec(
        "ITSM_BASE_URL", "院内 ITSM 基址", ("outbound",), secret=False
    ),
    "ITSM_TOKEN": CredentialSpec(
        "ITSM_TOKEN", "院内 ITSM Bearer token", ("outbound",)
    ),
    "MODEL_BASE_URL": CredentialSpec(
        "MODEL_BASE_URL", "OpenAI-compatible 端点基址", ("merge-semantic",), secret=False
    ),
    "MODEL_API_KEY": CredentialSpec(
        "MODEL_API_KEY", "模型端点 API key", ("merge-semantic",)
    ),
    "MODEL_NAME": CredentialSpec(
        "MODEL_NAME", "模型名", ("merge-semantic",), secret=False
    ),
    "MODEL_TIMEOUT_SECONDS": CredentialSpec(
        "MODEL_TIMEOUT_SECONDS", "模型调用超时秒数", ("merge-semantic",),
        default="30", secret=False,
    ),
}


class ConfigError(RuntimeError):
    """缺凭据 / 配置不可读。带可读的变量名与所需子命令。"""

    def __init__(self, missing: list[str], command: str = "") -> None:
        self.missing = missing
        self.command = command
        names = ", ".join(missing)
        if command:
            msg = (
                f"缺少必需的环境变量：{names}。"
                f"子命令/阶段 {command} 需要它们；请设置后重试（凭据不会写入日志或产物）。"
            )
        else:
            msg = f"缺少必需的环境变量：{names}。请设置后重试。"
        super().__init__(msg)


def _raw(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return None
    return value


def get(name: str, *, command: str = "") -> str:
    """读一个凭据位；缺失时按规格报错或用显式默认值。

    ``name`` 不在 :data:`CREDENTIALS` 中时按「未登记的凭据」报错，
    避免业务层拼错变量名后静默读到空串。
    """
    spec = CREDENTIALS.get(name)
    if spec is None:
        raise ConfigError([name], command)
    value = _raw(name)
    if value is not None:
        return value
    if spec.default is not None:
        return spec.default
    raise ConfigError([name], command or (spec.needed_by[0] if spec.needed_by else ""))


def require(names: list[str], *, command: str = "") -> dict[str, str]:
    """一次读多个凭据位；任一缺失即汇总报错（不静默顶替）。"""
    missing = [n for n in names if _raw(n) is None and CREDENTIALS.get(n, CredentialSpec(n, "", ())).default is None]
    if missing:
        raise ConfigError(missing, command)
    return {n: get(n, command=command) for n in names}


def is_configured(name: str) -> bool:
    """凭据是否已设置（只判存在，不读值——doctor 用）。"""
    return _raw(name) is not None


def status() -> dict[str, bool]:
    """所有凭据位的存在性；只报 True/False，绝不报值。"""
    return {name: is_configured(name) for name in CREDENTIALS}


def redact(text: str) -> str:
    """把文本中出现的凭据明文替换为占位符，供日志/产物落盘前调用。

    只处理已设置且非空的环境变量值；按长度降序替换，避免短值先替换
    导致长值残留。敏感位与非敏感位都抹（非敏感位如基址也不该进日志）。
    """
    result = text
    values = {_raw(name) for name in CREDENTIALS}
    for value in sorted((v for v in values if v), key=len, reverse=True):
        result = result.replace(value, "***REDACTED***")
    return result


def reset_cache() -> None:
    """保留给测试：本模块无缓存，此函数仅作契约占位（幂等）。"""
    return None
