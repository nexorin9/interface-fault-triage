"""任务 10：装饰器自注册 + 未注册类型显式报错 + 新增估算器不改路由代码。"""

from __future__ import annotations

import pytest

import fault_triage._estimator_registry as registry_mod
from fault_triage.estimators import (
    DomainResult,
    EstimatorNotRegisteredError,
    available_estimators,
    get_estimator,
    is_registered,
    register_estimator,
)
from fault_triage.routing import DOMAIN_TYPES, route_text


def test_five_builtin_estimators_are_self_registered():
    for name in DOMAIN_TYPES:
        assert is_registered(name)
        assert callable(get_estimator(name))
    assert set(DOMAIN_TYPES) <= set(available_estimators())


def test_register_new_estimator_is_routable_without_touching_routing():
    @register_estimator("custom_probe")
    def custom_probe(items):
        return DomainResult(score=0.25, detail={"source": "custom"})

    try:
        assert get_estimator("custom_probe") is custom_probe
        decision = route_text("任意报文", forced_type="custom_probe")
        assert decision.chosen_estimator == "custom_probe"
        assert decision.detected_type == "custom_probe"
        assert decision.reason
    finally:
        registry_mod._ESTIMATORS.pop("custom_probe", None)


def test_unregistered_type_raises_readable_error():
    with pytest.raises(EstimatorNotRegisteredError) as exc:
        get_estimator("no_such_domain")
    message = str(exc.value)
    assert "no_such_domain" in message
    assert "可用键" in message
    assert "register_estimator" in message

    with pytest.raises(EstimatorNotRegisteredError):
        route_text("任意报文", forced_type="no_such_domain")
