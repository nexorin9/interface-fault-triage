"""estimators 包入口。

Python 导入 ``fault_triage.estimators`` 时命中本包目录（目录优先于同名 .py）。
这里把 ``estimators.py`` 里的注册表以 importlib 载入为
``fault_triage._estimator_registry``，再提升到包级 API；随后导入五个域模块触发
装饰器自注册。注册表实现仍只有 ``estimators.py`` 一份。
"""

from __future__ import annotations

import importlib.util as _importlib_util
import sys as _sys
from pathlib import Path as _Path

_REGISTRY_PATH = _Path(__file__).resolve().parent.parent / "estimators.py"
_SPEC = _importlib_util.spec_from_file_location(
    "fault_triage._estimator_registry", _REGISTRY_PATH
)
if _SPEC is None or _SPEC.loader is None:  # pragma: no cover - 安装异常兜底
    raise ImportError(f"无法载入估算器注册表：{_REGISTRY_PATH}")
_REGISTRY = _importlib_util.module_from_spec(_SPEC)
_sys.modules[_SPEC.name] = _REGISTRY
_SPEC.loader.exec_module(_REGISTRY)

DomainResult = _REGISTRY.DomainResult
EstimatorNotRegisteredError = _REGISTRY.EstimatorNotRegisteredError
register_estimator = _REGISTRY.register_estimator
get_estimator = _REGISTRY.get_estimator
is_registered = _REGISTRY.is_registered
available_estimators = _REGISTRY.available_estimators
registered_names = _REGISTRY.registered_names

__all__ = [
    "DomainResult",
    "EstimatorNotRegisteredError",
    "register_estimator",
    "get_estimator",
    "is_registered",
    "available_estimators",
    "registered_names",
    "log_domain",
    "json_domain",
    "prose_domain",
    "diff_domain",
    "field_domain",
]

# 导入即触发五个域估算器的 @register_estimator 自注册；路由代码无需改动。
from . import diff_domain, field_domain, json_domain, log_domain, prose_domain  # noqa: E402,F401
