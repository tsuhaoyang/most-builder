"""ADR-048：簡易登入 session 簽章／驗簽、登入限流、啟動警告。"""
from __future__ import annotations

import logging

import pytest

from ddm_v2.auth import session as S
from ddm_v2.auth.startup_checks import warn_if_identity_config_insecure

pytestmark = pytest.mark.unit

KEY = b"k" * 32


def test_sign_verify_roundtrip():
    tok = S.sign_session("E001", secret=KEY, ttl_seconds=60, now=1000)
    assert S.verify_session(tok, secret=KEY, now=1010) == "E001"


def test_expired_rejected():
    tok = S.sign_session("E001", secret=KEY, ttl_seconds=60, now=1000)
    assert S.verify_session(tok, secret=KEY, now=1060) is None


def test_tampered_payload_or_mac_rejected():
    tok = S.sign_session("E001", secret=KEY, ttl_seconds=60, now=1000)
    payload, mac = tok.split(".")
    forged = S.sign_session("ADMIN", secret=KEY, ttl_seconds=60, now=1000).split(".")[0]
    assert S.verify_session(f"{forged}.{mac}", secret=KEY, now=1001) is None
    assert S.verify_session(f"{payload}.{mac[:-2]}xx", secret=KEY, now=1001) is None
    assert S.verify_session(tok, secret=b"other" * 8, now=1001) is None


@pytest.mark.parametrize("bad", [None, "", "abc", "a.b.c", ".", "x."])
def test_garbage_rejected(bad):
    assert S.verify_session(bad, secret=KEY, now=1) is None


def test_ttl_env(monkeypatch):
    monkeypatch.setenv(S.TTL_ENV, "2")
    assert S.session_ttl_seconds() == 7200
    monkeypatch.setenv(S.TTL_ENV, "oops")
    assert S.session_ttl_seconds() == 8 * 3600


def test_secret_production_requires_env(monkeypatch):
    monkeypatch.delenv(S.SECRET_ENV, raising=False)
    monkeypatch.setenv("ENV", "production")
    with pytest.raises(RuntimeError):
        S.get_secret()
    monkeypatch.setenv(S.SECRET_ENV, "s" * 32)
    assert S.get_secret() == b"s" * 32


def test_secret_too_short_rejected_even_outside_production(monkeypatch):
    monkeypatch.setenv(S.SECRET_ENV, "short")
    monkeypatch.setenv("ENV", "development")
    with pytest.raises(RuntimeError):
        S.get_secret()


def test_secret_unset_non_production_uses_random(monkeypatch):
    monkeypatch.delenv(S.SECRET_ENV, raising=False)
    monkeypatch.setenv("ENV", "development")
    assert len(S.get_secret()) >= 32


def test_non_ascii_overlong_and_bool_exp_return_none_not_500():
    assert S.verify_session("é.é", secret=KEY, now=1) is None
    assert S.verify_session("中文.簽章", secret=KEY, now=1) is None
    assert S.verify_session("a." + "b" * 600, secret=KEY, now=1) is None
    payload = S._b64(b'{"e":"E1","exp":true}')
    assert S.verify_session(f"{payload}.{S._mac(payload, KEY)}", secret=KEY, now=0) is None


def test_throttle_blocks_then_expires(monkeypatch):
    monkeypatch.setenv(S.MAX_FAILS_ENV, "3")
    monkeypatch.setenv(S.WINDOW_ENV, "60")
    t = S.LoginThrottle()
    for i in range(3):
        assert not t.blocked(["emp:1"], now=100 + i)
        t.record_failure(["emp:1"], now=100 + i)
    assert t.blocked(["emp:1"], now=110)
    assert not t.blocked(["emp:2"], now=110)
    assert not t.blocked(["emp:1"], now=170)  # 視窗過了
    t.record_failure(["emp:x"], now=200)
    t.clear("emp:x")
    assert not t.blocked(["emp:x"], now=200)


def test_jit_switch(monkeypatch):
    monkeypatch.delenv("DDM_AUTH_MODE", raising=False)
    monkeypatch.delenv("DDM_AUTH_JIT", raising=False)
    assert S.jit_enabled()
    monkeypatch.setenv("DDM_AUTH_JIT", "off")
    assert not S.jit_enabled()
    monkeypatch.delenv("DDM_AUTH_JIT")
    monkeypatch.setenv("DDM_AUTH_MODE", "simple")
    assert not S.jit_enabled()


def test_simple_mode_startup_warning(monkeypatch, caplog):
    monkeypatch.setenv("DDM_AUTH_MODE", "simple")
    monkeypatch.setenv(S.SECRET_ENV, "x" * 32)
    monkeypatch.delenv("AUTH_DEV_USER", raising=False)
    with caplog.at_level(logging.WARNING):
        warn_if_identity_config_insecure()
    assert any("DDM_AUTH_MODE=simple" in r.getMessage() and "沒有密碼" in r.getMessage() for r in caplog.records)


def test_simple_mode_production_without_secret_refuses_start(monkeypatch):
    monkeypatch.setenv("DDM_AUTH_MODE", "simple")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv(S.SECRET_ENV, raising=False)
    with pytest.raises(RuntimeError):
        warn_if_identity_config_insecure()


@pytest.mark.parametrize("env", [None, "production", "staging"])
def test_simple_mode_with_dev_user_refuses_unless_explicit_development(monkeypatch, env):
    monkeypatch.setenv("DDM_AUTH_MODE", "simple")
    monkeypatch.setenv(S.SECRET_ENV, "x" * 32)
    monkeypatch.setenv("AUTH_DEV_USER", "IEC1")
    if env is None:
        monkeypatch.delenv("ENV", raising=False)
    else:
        monkeypatch.setenv("ENV", env)
    with pytest.raises(RuntimeError):
        warn_if_identity_config_insecure()
    monkeypatch.setenv("ENV", "development")
    warn_if_identity_config_insecure()  # 明確 development 才放行


def test_throttle_ip_and_employee_thresholds_are_separate(monkeypatch):
    monkeypatch.setenv(S.MAX_FAILS_ENV, "3")
    monkeypatch.setenv(S.MAX_FAILS_IP_ENV, "10")
    t = S.LoginThrottle()
    for i in range(3):
        t.record_failure(["ip:1", "emp:a"], now=100 + i)
    assert t.blocked(["ip:1", "emp:a"], now=110)
    assert t.blocked(["emp:a"], now=110)
    assert not t.blocked(["ip:1", "emp:b"], now=110)  # 同 IP 3 次未達 IP 門檻 10
    for i in range(7):
        t.record_failure(["ip:1"], now=120 + i)
    assert t.blocked(["ip:1"], now=130)


def test_throttle_lru_evicts_oldest_not_everything(monkeypatch):
    monkeypatch.setattr(S, "_MAX_KEYS", 3)
    t = S.LoginThrottle()
    for i, k in enumerate(["emp:a", "emp:b", "emp:c"]):
        t.record_failure([k], now=100 + i)
    t.record_failure(["emp:a"], now=110)  # a 變成最近
    t.record_failure(["emp:d"], now=111)  # 超量 → 淘汰最舊的 b
    assert list(t._fails) == ["emp:c", "emp:a", "emp:d"]


def test_csrf_origin_allowlist(monkeypatch):
    from starlette.requests import Request

    from ddm_v2.exceptions import ForbiddenError

    def req(origin, host="app.local", header=True):
        h = [(b"host", host.encode())]
        if origin:
            h.append((b"origin", origin.encode()))
        if header:
            h.append((b"x-requested-with", b"ddm"))
        return Request({"type": "http", "method": "POST", "headers": h})

    S.check_csrf(req(None))
    S.check_csrf(req("http://app.local"))
    with pytest.raises(ForbiddenError):
        S.check_csrf(req("http://evil.example"))
    with pytest.raises(ForbiddenError):
        S.check_csrf(req(None, header=False))
    S.check_csrf(req(None, header=False), require_header=False)
    monkeypatch.setenv(S.ALLOWED_ORIGINS_ENV, "https://front.example, http://x.example/")
    S.check_csrf(req("https://front.example"))
    S.check_csrf(req("http://x.example"))
    with pytest.raises(ForbiddenError):
        S.check_csrf(req("http://app.local"))  # 有白名單就只認白名單
