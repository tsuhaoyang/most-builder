"""ADR-048：簡易員編登入（無密碼；員編須已開通）。"""
from __future__ import annotations

import uuid

import httpx
import pytest
import pytest_asyncio

from ddm_v2.auth import session as S
from ddm_v2.models.v2.auth import AppUser

pytestmark = pytest.mark.integration

CSRF = {"X-Requested-With": "ddm"}


@pytest_asyncio.fixture
async def sc(db_ctx, db_session, monkeypatch):
    """simple 模式的 client：沒有 AUTH_DEV_USER、沒有預設 X-Username，cookie 由 client 自管。"""
    monkeypatch.setenv("DDM_AUTH_MODE", "simple")
    monkeypatch.setenv(S.SECRET_ENV, "test-secret-0123456789-0123456789-ab")
    monkeypatch.delenv("AUTH_DEV_USER", raising=False)
    monkeypatch.delenv("DDM_AUTH_JIT", raising=False)
    S.login_throttle.reset()

    from ddm_v2.database import get_db_session
    from ddm_v2.main import create_app

    app = create_app()

    async def _txn_session():
        async with db_ctx() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_session] = _txn_session
    for emp, roles, active in [("S_ADMIN", ["admin"], True), ("S_IE", ["analyst"], True), ("S_OFF", ["analyst"], False)]:
        db_session.add(AppUser(id=uuid.uuid4(), employee_no=emp, display_name=emp.title(), roles=roles, is_active=active))
    await db_session.flush()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c
    S.login_throttle.reset()


async def _login(c, emp):
    return await c.post("/api/v2/auth/login", json={"employee_no": emp})


async def test_login_success_sets_signed_httponly_cookie_and_me(sc):
    r = await _login(sc, "S_IE")
    assert r.status_code == 200
    assert r.json() == {"employee_no": "S_IE", "roles": ["analyst"], "display_name": "S_Ie", "session_login": True}
    sc_hdr = r.headers["set-cookie"]
    assert "HttpOnly" in sc_hdr and "SameSite=lax" in sc_hdr.replace("Lax", "lax") and "Max-Age=28800" in sc_hdr
    me = await sc.get("/api/v2/auth/me")
    assert me.status_code == 200 and me.json()["employee_no"] == "S_IE"
    assert (await sc.get("/api/v2/me")).json()["employee_no"] == "S_IE"


async def test_login_trims_whitespace(sc):
    assert (await _login(sc, "  S_IE \t")).json()["employee_no"] == "S_IE"


@pytest.mark.parametrize("emp", ["NOBODY", "S_OFF", "   "])
async def test_login_rejected_same_message(sc, emp):
    r = await _login(sc, emp)
    assert r.status_code == 401
    assert r.json()["error"]["message"] == "尚未開通或已停用，請聯絡管理者"
    assert "set-cookie" not in r.headers
    assert (await sc.get("/api/v2/auth/me")).status_code == 401


async def test_me_without_login_401(sc):
    assert (await sc.get("/api/v2/auth/me")).status_code == 401
    r = await sc.get("/api/v2/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


async def test_tampered_cookie_rejected(sc):
    await _login(sc, "S_ADMIN")
    tok = sc.cookies.get(S.SESSION_COOKIE)
    forged = S.sign_session("S_ADMIN", secret=b"wrong-secret")
    for bad in (tok[:-3] + "AAA", forged):
        sc.cookies.clear()
        sc.cookies.set(S.SESSION_COOKIE, bad)
        assert (await sc.get("/api/v2/auth/me")).status_code == 401
        assert (await sc.get("/api/v2/me")).status_code == 401


async def test_expired_cookie_rejected(sc):
    sc.cookies.set(S.SESSION_COOKIE, S.sign_session("S_ADMIN", ttl_seconds=60, now=1.0))
    assert (await sc.get("/api/v2/auth/me")).status_code == 401


async def test_logout_clears_cookie_client_side_only(sc):
    """文件化行為（ADR-048 已知限制）：logout 只清用戶端 cookie，無伺服器端失效；
    已外洩的 cookie 在有效期內仍可用，但「停用帳號即失效」（見 test_deactivated_after_login_is_rejected）。"""
    await _login(sc, "S_IE")
    r = await sc.post("/api/v2/auth/logout", headers=CSRF)
    assert r.status_code == 200 and "Max-Age=0" in r.headers["set-cookie"]
    assert (await sc.get("/api/v2/auth/me")).status_code == 401  # client 的 cookie 已被清掉


async def test_login_logout_csrf(sc):
    r = await sc.post("/api/v2/auth/login", json={"employee_no": "S_IE"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_REJECTED"
    assert (await sc.post("/api/v2/auth/login", json={"employee_no": "S_IE"}, headers={"Origin": "http://test"})).status_code == 200
    r = await sc.post("/api/v2/auth/logout")  # 缺自訂 header
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_REJECTED"
    r = await sc.post("/api/v2/auth/logout", headers={**CSRF, "Origin": "http://evil.example"})
    assert r.status_code == 403
    assert (await sc.get("/api/v2/auth/me")).status_code == 200  # 被擋的 logout 沒清 cookie


async def test_oversized_and_non_ascii_cookie_is_401_not_500(sc):
    for raw in ("ddm_session=é.é".encode(), ("ddm_session=x." + "y" * 600).encode()):
        for path in ("/api/v2/auth/me", "/api/v2/me"):
            assert (await sc.get(path, headers={"cookie": raw})).status_code == 401


async def test_deactivated_after_login_is_rejected(sc, db_session):
    await _login(sc, "S_IE")
    u = await db_session.get(AppUser, (await db_session.execute(
        __import__("sqlalchemy").select(AppUser.id).where(AppUser.employee_no == "S_IE"))).scalar_one())
    u.is_active = False
    await db_session.flush()
    assert (await sc.get("/api/v2/auth/me")).status_code == 401
    assert (await sc.get("/api/v2/me")).status_code == 403


async def test_brute_force_throttled(sc, monkeypatch):
    monkeypatch.setenv(S.MAX_FAILS_ENV, "3")
    for _ in range(3):
        assert (await _login(sc, "NOBODY")).status_code == 401
    r = await _login(sc, "NOBODY")
    assert r.status_code == 429
    assert (await _login(sc, "S_IE")).status_code == 200  # IP 門檻（預設 30）與員編門檻分開，其他員編不受影響


async def test_ip_threshold_blocks_everyone(sc, monkeypatch):
    monkeypatch.setenv(S.MAX_FAILS_IP_ENV, "3")
    for i in range(3):
        assert (await _login(sc, f"NOBODY{i}")).status_code == 401
    assert (await _login(sc, "S_IE")).status_code == 429


async def test_x_username_ignored_in_simple_mode(sc):
    r = await sc.get("/api/v2/me", headers={"X-Username": "S_ADMIN"})
    assert r.status_code == 401
    r = await sc.get("/api/v2/auth/me", headers={"X-Username": "S_ADMIN"})
    assert r.status_code == 401


async def test_jit_disabled_in_simple_mode(sc, db_session):
    # 簽章合法但員編沒開通（例如被刪）：403 尚未開通，且不會建立使用者
    sc.cookies.set(S.SESSION_COOKIE, S.sign_session("GHOST"))
    r = await sc.get("/api/v2/me")
    assert r.status_code == 403 and r.json()["error"]["code"] == "USER_NOT_PROVISIONED"
    from sqlalchemy import select
    assert (await db_session.execute(select(AppUser).where(AppUser.employee_no == "GHOST"))).first() is None


async def test_jit_off_switch_in_gateway_mode(sc, monkeypatch):
    monkeypatch.setenv("DDM_AUTH_MODE", "gateway")
    r = await sc.get("/api/v2/me", headers={"X-Username": "JIT_DEFAULT"})
    assert r.status_code == 200  # 預設 JIT 行為不變
    monkeypatch.setenv("DDM_AUTH_JIT", "off")
    r = await sc.get("/api/v2/me", headers={"X-Username": "JIT_BLOCKED"})
    assert r.status_code == 403


async def test_dev_user_still_wins_in_simple_mode(sc, monkeypatch):
    monkeypatch.setenv("AUTH_DEV_USER", "S_ADMIN")
    r = await sc.get("/api/v2/auth/me")
    assert r.status_code == 200 and r.json()["session_login"] is False
    monkeypatch.setenv("ENV", "production")  # production 忽略 dev override
    assert (await sc.get("/api/v2/auth/me")).status_code == 401


async def test_login_disabled_outside_simple_mode(sc, monkeypatch):
    monkeypatch.setenv("DDM_AUTH_MODE", "gateway")
    assert (await _login(sc, "S_IE")).status_code == 409


# ---- CSRF ----

async def test_csrf_unsafe_requests_need_header_and_same_origin(sc):
    await _login(sc, "S_ADMIN")
    body = {"employee_no": "S_NEW", "roles": ["analyst"]}
    r = await sc.post("/api/v2/admin/users", json=body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_REJECTED"
    r = await sc.post("/api/v2/admin/users", json=body, headers={**CSRF, "Origin": "http://evil.example"})
    assert r.status_code == 403
    r = await sc.post("/api/v2/admin/users", json=body, headers={**CSRF, "Origin": "http://test"})
    assert r.status_code == 200
    assert (await sc.get("/api/v2/admin/users")).status_code == 200  # GET 不需要 header


# ---- admin 事先開通 ----

async def test_admin_precreates_user_who_can_then_login(sc):
    await _login(sc, "S_ADMIN")
    r = await sc.post("/api/v2/admin/users", headers=CSRF,
                      json={"employee_no": " S_NEW ", "display_name": "新人", "roles": ["analyst", "analyst"]})
    assert r.status_code == 200 and r.json()["employee_no"] == "S_NEW" and r.json()["roles"] == ["analyst"]
    await sc.post("/api/v2/auth/logout", headers=CSRF)
    r = await _login(sc, "S_NEW")
    assert r.status_code == 200 and r.json()["display_name"] == "新人"


async def test_admin_role_rules(sc):
    await _login(sc, "S_ADMIN")
    post = lambda body: sc.post("/api/v2/admin/users", headers=CSRF, json=body)  # noqa: E731
    r = await post({"employee_no": "S_V", "roles": ["viewer"]})
    assert r.status_code == 200 and r.json()["roles"] == []  # viewer＝無角色
    assert (await post({"employee_no": "S_X", "roles": ["wizard"]})).status_code == 422
    assert (await post({"employee_no": "  ", "roles": []})).status_code == 422
    assert (await post({"employee_no": "S_ADMIN", "roles": ["analyst"]})).status_code == 409  # 不可自降
    assert (await sc.patch("/api/v2/admin/users/S_ADMIN", headers=CSRF, json={"is_active": False})).status_code == 409
    assert (await post({"employee_no": "S_V", "roles": [], "site_ids": [str(uuid.uuid4())]})).status_code == 422  # 不存在的廠區
    assert (await _login(sc, "")).status_code == 422  # LoginIn.employee_no 必填


async def test_non_admin_cannot_create_users(sc):
    await _login(sc, "S_IE")
    r = await sc.post("/api/v2/admin/users", headers=CSRF, json={"employee_no": "S_Z", "roles": ["admin"]})
    assert r.status_code == 403


async def test_last_admin_guard_blocks_when_actor_is_not_target(sc, db_session):
    """循序請求時 actor 自己就是啟用 admin，所以 API 層碰不到；守衛是給並發（互相降權／停用）用的。
    這裡直接驗 helper：只剩一位啟用 admin 時，對其降權／停用回 409 last_admin；還有別人時放行。"""
    from sqlalchemy import select, update

    from ddm_v2.api.routes.v2.admin_users import _ensure_admin_remains
    from ddm_v2.exceptions import ConflictError
    await db_session.execute(update(AppUser).where(AppUser.employee_no != "S_ADMIN", AppUser.roles.contains(["admin"]))
                             .values(is_active=False))  # 測試 DB 可能有別的 admin；交易內停用，結束 rollback
    u = (await db_session.execute(select(AppUser).where(AppUser.employee_no == "S_ADMIN"))).scalar_one()
    with pytest.raises(ConflictError) as ei:
        await _ensure_admin_remains(db_session, u, stays_admin=False)
    assert ei.value.detail["reason"] == "last_admin"
    db_session.add(AppUser(id=uuid.uuid4(), employee_no="S_A2", roles=["admin"], is_active=True))
    await db_session.flush()
    await _ensure_admin_remains(db_session, u, stays_admin=False)  # 還有 S_A2 → 放行


async def test_upsert_reactivates_deactivated_employee(sc):
    await _login(sc, "S_ADMIN")
    r = await sc.post("/api/v2/admin/users", headers=CSRF, json={"employee_no": "S_OFF", "roles": ["analyst"]})
    assert r.status_code == 200
    assert r.json()["is_active"] is True and r.json()["reactivated"] is True and r.json()["created"] is False
    r = await sc.post("/api/v2/admin/users", headers=CSRF, json={"employee_no": "S_BRAND", "roles": []})
    assert r.json()["created"] is True and r.json()["reactivated"] is False
    await sc.post("/api/v2/auth/logout", headers=CSRF)
    assert (await _login(sc, "S_OFF")).status_code == 200
