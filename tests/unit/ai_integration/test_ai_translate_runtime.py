"""translate_runtime：開關、設定檢查、額度（V5）。"""
from __future__ import annotations

import pytest

from ddm_v2.ai_integration import translate_runtime as rt
from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind

pytestmark = pytest.mark.unit

BASE = {
    "DDM_AI_SERVICE_ENABLED": "1", "DDM_AI_SERVICE_BASE_URL": "https://ai.internal",
    "DDM_AI_SERVICE_ALLOWED_HOSTS": "ai.internal", "DDM_AI_SERVICE_KEY": "k" * 32,
    "DDM_AI_SERVICE_BUNDLE_CODE": "most-wi-motion-parse-poc006",
}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in list(BASE) + ["DDM_AI_TRANSLATE_ENABLED", "DDM_AI_TRANSLATE_BUNDLE_CODE", "DDM_AI_SERVICE_KEY_FILE"]:
        monkeypatch.delenv(k, raising=False)
    rt.reset_for_tests(None)
    yield
    rt.reset_for_tests(None)


def _env(monkeypatch, **extra):
    for k, v in {**BASE, **extra}.items():
        monkeypatch.setenv(k, v)


def test_off_unless_both_switches_are_on(monkeypatch):
    _env(monkeypatch)  # 沒開翻譯開關
    r = rt.get_runtime()
    assert not r.available and r.reason is AiServiceErrorKind.DISABLED and r.client is None


def test_translate_switch_alone_is_not_enough(monkeypatch):
    _env(monkeypatch, DDM_AI_SERVICE_ENABLED="0", DDM_AI_TRANSLATE_ENABLED="1")
    assert rt.get_runtime().reason is AiServiceErrorKind.DISABLED


def test_available_when_configured(monkeypatch):
    monkeypatch.setattr("ddm_v2.ai_integration.config.default_resolver", lambda h, p: ["10.0.0.9"])
    _env(monkeypatch, DDM_AI_TRANSLATE_ENABLED="1")
    r = rt.get_runtime()
    assert r.available and r.client is not None and r.bundle_code == "most-text-translate-poc001"
    assert rt.get_runtime() is r  # 單例


def test_parse_bundle_is_refused_as_translate_bundle(monkeypatch):
    monkeypatch.setattr("ddm_v2.ai_integration.config.default_resolver", lambda h, p: ["10.0.0.9"])
    _env(monkeypatch, DDM_AI_TRANSLATE_ENABLED="1", DDM_AI_TRANSLATE_BUNDLE_CODE="most-wi-motion-parse-poc006")
    r = rt.get_runtime()
    assert not r.available and r.reason is AiServiceErrorKind.MISCONFIGURED


def test_bad_config_never_raises(monkeypatch):
    _env(monkeypatch, DDM_AI_TRANSLATE_ENABLED="1", DDM_AI_SERVICE_TIMEOUT_S="nope")
    assert not rt.get_runtime().available


class _Clock:
    t = 0.0

    def __call__(self) -> float:
        return self.t


def test_guard_per_user_per_minute_and_daily():
    clock = _Clock()
    g = rt.TranslateGuard(per_user_per_minute=5, daily_budget=8, clock=clock)
    g.charge("a", 5)
    with pytest.raises(AiServiceError) as e:
        g.charge("a", 1)
    assert e.value.kind is AiServiceErrorKind.QUOTA_EXCEEDED
    g.charge("b", 3)  # 別人不受每分鐘限制，但共用每日額度（5+3=8）
    with pytest.raises(AiServiceError):
        g.charge("b", 1)
    clock.t = 61.0
    with pytest.raises(AiServiceError):  # 每分鐘視窗過了，但每日用完
        g.charge("a", 1)


def test_guard_rejected_charge_does_not_spend_and_needs_an_actor():
    g = rt.TranslateGuard(per_user_per_minute=5, daily_budget=100, clock=_Clock())
    with pytest.raises(AiServiceError):
        g.charge("a", 6)
    g.charge("a", 5)  # 被拒的那次沒有扣
    with pytest.raises(ValueError):
        g.charge("", 1)


def test_refund_returns_the_quota_once():
    g = rt.TranslateGuard(per_user_per_minute=5, daily_budget=5, clock=_Clock())
    receipt = g.charge("a", 5)
    with pytest.raises(AiServiceError):
        g.charge("a", 1)
    g.refund(receipt)
    g.refund(receipt)  # 重複退不會多退
    g.charge("a", 5)
    with pytest.raises(AiServiceError):
        g.charge("a", 1)


def test_daily_remaining_resets_on_a_new_day():
    from datetime import datetime, timezone

    day = {"d": datetime(2026, 12, 15, tzinfo=timezone.utc)}
    g = rt.TranslateGuard(per_user_per_minute=100, daily_budget=10, clock=_Clock(), now=lambda: day["d"])
    g.charge("a", 4)
    assert g.daily_remaining() == 6 and g.daily_budget == 10
    day["d"] = datetime(2026, 12, 16, tzinfo=timezone.utc)
    assert g.daily_remaining() == 10


def test_auto_translate_interval_setting_falls_back_on_bad_values(monkeypatch):
    from ddm_v2.settings import _parse_float

    assert _parse_float(None, 30.0) == 30.0 and _parse_float("", 30.0) == 30.0
    assert _parse_float("abc", 30.0) == 30.0 and _parse_float("12", 30.0) == 12.0


def test_available_is_the_smaller_of_the_minute_and_day_quota():
    from ddm_v2.ai_integration.translate_runtime import TranslateGuard

    t = [0.0]
    g = TranslateGuard(per_user_per_minute=30, daily_budget=50, clock=lambda: t[0])
    assert g.available("u1") == 30
    g.charge("u1", 25)
    assert g.available("u1") == 5 and g.available("u2") == 25, "每分鐘按人算，每日是共用"
    t[0] = 61.0
    assert g.available("u1") == 25, "一分鐘後每分鐘額度回來，但每日只剩 25"
