"""估算器注册表（装饰器自注册）。

沿用源产品 pipeline 的组装惯例：每个域估算器自带 ``@register_estimator('log')``
声明自己，路由只按注册键查找，**新增估算器不改路由代码**。未注册类型显式报错，
绝不静默走默认分支。

注：本文件与同名的 ``estimators/`` 包目录共存。Python 导入 ``fault_triage.estimators``
时命中包目录，``estimators/__init__.py`` 会用 importlib 把本文件作为
``fault_triage._estimator_registry`` 载入并把 API 提升到包级。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

__all__ = [
    "DomainResult",
    "EstimatorNotRegisteredError",
    "register_estimator",
    "get_estimator",
    "is_registered",
    "available_estimators",
    "registered_names",
]

#: 注册键 → 估算器函数。键即报文类型（log/json/prose/diff/field）。
_ESTIMATORS: dict[str, Callable[..., "DomainResult"]] = {}


class EstimatorNotRegisteredError(LookupError):
    """路由指向了未注册的估算器键——显式失败，不静默兜底。"""


@dataclass(frozen=True)
class DomainResult:
    """所有分域估算器的统一返回：0–1 冗余分 + 可解释字段 + 异常计数。"""

    score: float
    detail: dict[str, Any] = field(default_factory=dict)
    anomalies: int = 0

    def __post_init__(self) -> None:
        # 分数恒在 [0, 1]，避免下游门控拿到越界值
        object.__setattr__(self, "score", min(1.0, max(0.0, float(self.score))))

    def __getitem__(self, key: str) -> Any:
        """兼容 ``result['bucket_size']`` 形式的读取。"""
        return self.detail[key]

    def as_dict(self) -> dict[str, Any]:
        return {"score": self.score, "anomalies": self.anomalies, **self.detail}


def register_estimator(name: str) -> Callable[[Callable], Callable]:
    """装饰器：把估算器函数注册到 ``name`` 键下。

    重复注册同一键以最后一次为准（便于测试替身覆盖），但始终显式登记。
    """

    def decorate(fn: Callable) -> Callable:
        if not isinstance(name, str) or not name:
            raise ValueError("估算器注册键必须是非空字符串")
        _ESTIMATORS[name] = fn
        setattr(fn, "estimator_name", name)
        return fn

    return decorate


def get_estimator(name: str) -> Callable[..., DomainResult]:
    """按注册键取估算器；未注册时报错并列出当前可用键。"""
    if name not in _ESTIMATORS:
        available = ", ".join(sorted(_ESTIMATORS)) or "(空)"
        raise EstimatorNotRegisteredError(
            f"估算器类型 {name!r} 未注册；当前可用键：{available}。"
            f"请用 @register_estimator({name!r}) 注册后再路由，不要静默走默认分支。"
        )
    return _ESTIMATORS[name]


def is_registered(name: str) -> bool:
    return name in _ESTIMATORS


def available_estimators() -> tuple[str, ...]:
    return tuple(sorted(_ESTIMATORS))


def registered_names() -> tuple[str, ...]:
    """``available_estimators`` 的别名，便于阅读。"""
    return available_estimators()
