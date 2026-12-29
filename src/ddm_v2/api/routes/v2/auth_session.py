"""簡易員編登入（ADR-048）：login / logout / me。

`DDM_AUTH_MODE=simple` 才能登入；其他模式 login 回 409，`/auth/me` 仍可用（回 gateway/dev 解析出的身分）。
沒有密碼：員編必須已由 admin 在「使用者管理」開通且啟用，否則一律 401「尚未開通或已停用」（不區分不存在與停用）。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.identity import resolve_identity
from ddm_v2.auth.session import (
    SESSION_COOKIE,
    check_csrf,
    cookie_secure,
    is_simple_mode,
    login_throttle,
    session_ttl_seconds,
    sign_session,
    verify_session,
)
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, RateLimitedError, UnauthorizedError
from ddm_v2.models.v2.auth import AppUser
from ddm_v2.schemas.v2.auth import AuthMeOut, LoginIn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/auth", tags=["v2-auth"])

NOT_PROVISIONED_MSG = "尚未開通或已停用，請聯絡管理者"


def _mask(emp: str) -> str:
    """失敗登入的員編不記原文：只記長度與前 2 碼。"""
    return f"len={len(emp)} prefix={emp[:2]}**"


def _out(u: AppUser, *, session_login: bool) -> AuthMeOut:
    return AuthMeOut(employee_no=u.employee_no, roles=list(u.roles or []), display_name=u.display_name,
                     session_login=session_login)


def _unauth(msg: str = NOT_PROVISIONED_MSG) -> UnauthorizedError:
    return UnauthorizedError(msg, detail={"code": ErrorCode.UNAUTHORIZED})


@router.post("/login", response_model=AuthMeOut)
async def login(payload: LoginIn, request: Request, response: Response,
                session: AsyncSession = Depends(get_db_session, scope="function")) -> AuthMeOut:
    check_csrf(request, require_header=False)  # login 沒有既有 session，只驗 Origin
    if not is_simple_mode():
        raise ConflictError("簡易登入未啟用",
                            detail={"code": ErrorCode.CONFLICT, "reason": "simple_login_disabled"})
    emp = payload.employee_no.strip()
    ip = request.client.host if request.client else "unknown"
    keys = [f"ip:{ip}", f"emp:{emp}"]
    if login_throttle.blocked(keys):
        raise RateLimitedError("嘗試次數過多，請稍後再試", detail={"code": ErrorCode.RATE_LIMITED})
    u = None
    if emp:
        u = (await session.execute(select(AppUser).where(AppUser.employee_no == emp))).scalar_one_or_none()
    if u is None or not u.is_active:
        login_throttle.record_failure(keys)
        logger.info("simple login rejected: employee_no(%s) ip=%s", _mask(emp), ip)
        raise _unauth()
    login_throttle.clear(f"emp:{emp}")
    logger.info("simple login ok: employee_no=%s ip=%s", u.employee_no, ip)
    response.set_cookie(SESSION_COOKIE, sign_session(u.employee_no), max_age=session_ttl_seconds(), httponly=True,
                        samesite="lax", secure=cookie_secure(), path="/")
    return _out(u, session_login=True)


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    """只清用戶端 cookie；無伺服器端 session 狀態（ADR-048 已知限制：cookie 外洩時在有效期內可重放）。"""
    check_csrf(request)
    emp = verify_session(request.cookies.get(SESSION_COOKIE))
    logger.info("simple logout: employee_no=%s ip=%s", emp or "-", request.client.host if request.client else "unknown")
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=cookie_secure())
    return {"ok": True}


@router.get("/me", response_model=AuthMeOut)
async def auth_me(request: Request, session: AsyncSession = Depends(get_db_session, scope="function")) -> AuthMeOut:
    """目前身分。未登入、未開通、已停用一律 401（前端據此顯示登入頁）。"""
    ident = await resolve_identity(request)
    if ident is None:
        raise _unauth("未登入")
    u = (await session.execute(select(AppUser).where(AppUser.employee_no == ident.employee_no))).scalar_one_or_none()
    if u is None or not u.is_active:
        raise _unauth()
    return _out(u, session_login=ident.via_cookie)
