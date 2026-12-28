"""使用者角色管理 API（admin 限定）：list / upsert(授予角色) / patch(停用等)。

rbac-spec §4/§6。穩定鍵＝員工編號。
"""
from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, require_role
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError, ValidationError
from ddm_v2.models.v2.auth import AppUser
from ddm_v2.models.v2.org import Site
from ddm_v2.schemas.v2.auth import AppUserOut, AppUserPatchIn, AppUserUpsertIn

router = APIRouter(prefix="/api/v2/admin", tags=["v2-admin"])

# viewer＝無角色（roles=[]）；接受 "viewer" 當輸入但不存（ROLE_ORDER 以空集合視為 viewer）。
_VALID_ROLES = {"admin", "approver", "analyst", "viewer"}
audit_logger = logging.getLogger("ddm_v2.audit.app_user")


def _out(u: AppUser) -> AppUserOut:
    return AppUserOut(employee_no=u.employee_no, external_user_id=u.external_user_id, display_name=u.display_name,
                      roles=list(u.roles or []), site_ids=list(u.site_ids or []), is_active=u.is_active)


def _norm_roles(roles: list[str]) -> list[str]:
    """驗證並去掉 "viewer"（viewer＝空角色集合）、去重保序。"""
    _check_roles(roles)
    return [r for r in dict.fromkeys(roles) if r != "viewer"]


def _check_roles(roles: list[str]) -> None:
    bad = set(roles) - _VALID_ROLES
    if bad:
        msg = f"未知角色：{sorted(bad)}（合法 {sorted(_VALID_ROLES)}）"
        raise ValidationError(msg, detail={"code": ErrorCode.VALIDATION_ERROR, "field": "roles",
                                           "unknown": sorted(bad), "valid": sorted(_VALID_ROLES)})


_ADMIN_LOCK_KEY = 4801  # pg advisory xact lock：序列化「會改變 admin 集合」的並發請求（ADR-048）


async def _check_site_ids(session: AsyncSession, site_ids: list[uuid.UUID]) -> None:
    ids = set(site_ids)
    if not ids:
        return
    found = set((await session.execute(select(Site.id).where(Site.id.in_(ids)))).scalars())
    if ids - found:
        raise ValidationError("site_ids 含不存在的廠區", detail={"code": ErrorCode.VALIDATION_ERROR, "field": "site_ids",
                                                           "unknown": sorted(str(i) for i in ids - found)})


async def _ensure_admin_remains(session: AsyncSession, u: AppUser, *, stays_admin: bool) -> None:
    """變更後必須仍有 ≥1 位「啟用中的 admin」。先取交易級鎖，並發的降權／停用會排隊，後者看得到前者的結果。"""
    if stays_admin or not (u.is_active and "admin" in (u.roles or [])):  # 沒有減少啟用中的 admin → 不用查
        return
    emp = u.employee_no
    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _ADMIN_LOCK_KEY})
    n = (await session.execute(select(func.count()).select_from(AppUser).where(
        AppUser.is_active.is_(True), AppUser.roles.contains(["admin"]), AppUser.employee_no != emp))).scalar_one()
    if n < 1:
        raise ConflictError("不可移除最後一位啟用中的 admin", detail={"code": ErrorCode.CONFLICT,
                                                                 "reason": "last_admin", "resource": "last_admin"})


@router.get("/users", response_model=list[AppUserOut])
async def list_users(session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(require_role("admin"))) -> list[AppUserOut]:
    rows = (await session.execute(select(AppUser).order_by(AppUser.employee_no))).scalars().all()
    return [_out(u) for u in rows]


@router.post("/users", response_model=AppUserOut)
async def upsert_user(payload: AppUserUpsertIn, session: AsyncSession = Depends(get_db_session, scope="function"),
                      actor: CurrentUser = Depends(require_role("admin"))) -> AppUserOut:
    """事先開通使用者（ADR-048）：員編＋角色；員編已存在則更新角色／名稱。"""
    emp = payload.employee_no.strip()
    if not emp:
        raise ValidationError("員工編號不可為空", detail={"code": ErrorCode.VALIDATION_ERROR, "field": "employee_no"})
    roles = _norm_roles(payload.roles)
    if emp == actor.employee_no and "admin" not in roles:
        raise ConflictError("不可移除自己的 admin 角色", detail={"code": ErrorCode.CONFLICT,
                                                          "reason": "cannot_remove_own_admin", "resource": "cannot_remove_own_admin"})
    await _check_site_ids(session, payload.site_ids)
    u = (await session.execute(select(AppUser).where(AppUser.employee_no == emp).with_for_update())).scalar_one_or_none()
    created = u is None
    if u is None:
        u = AppUser(id=uuid.uuid4(), employee_no=emp)
        session.add(u)
    else:
        await _ensure_admin_remains(session, u, stays_admin="admin" in roles)
    reactivated = not created and not u.is_active
    before = None if created else list(u.roles or [])
    u.display_name = payload.display_name or emp
    u.roles = roles
    u.site_ids = payload.site_ids
    u.is_active = True  # POST ＝開通：已停用的員編重新啟用
    await session.flush()
    audit_logger.info("app_user %s: actor=%s employee_no=%s roles %s -> %s reactivated=%s",
                      "create" if created else "update", actor.employee_no, emp, before, roles, reactivated)
    return _out(u).model_copy(update={"created": created, "reactivated": reactivated})


@router.patch("/users/{employee_no}", response_model=AppUserOut)
async def patch_user(employee_no: str, payload: AppUserPatchIn, session: AsyncSession = Depends(get_db_session, scope="function"),
                     actor: CurrentUser = Depends(require_role("admin"))) -> AppUserOut:
    u = (await session.execute(select(AppUser).where(AppUser.employee_no == employee_no))).scalar_one_or_none()
    if u is None:
        msg = f"使用者不存在：{employee_no}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "app_user",
                                         "id": employee_no})
    if payload.site_ids is not None:
        await _check_site_ids(session, payload.site_ids)
    new_roles = _norm_roles(payload.roles) if payload.roles is not None else list(u.roles or [])
    new_active = u.is_active if payload.is_active is None else payload.is_active
    await _ensure_admin_remains(session, u, stays_admin="admin" in new_roles and new_active)
    if payload.roles is not None:
        payload.roles = new_roles
        # 防呆：不可移除自己的 admin（避免鎖死）
        if u.employee_no == actor.employee_no and "admin" not in payload.roles:
            raise ConflictError("不可移除自己的 admin 角色", detail={"code": ErrorCode.CONFLICT,
                                                              "reason": "cannot_remove_own_admin", "resource": "cannot_remove_own_admin"})
        u.roles = payload.roles
    if payload.site_ids is not None:
        u.site_ids = payload.site_ids
    if payload.display_name is not None:
        u.display_name = payload.display_name
    if payload.is_active is not None:
        if u.employee_no == actor.employee_no and payload.is_active is False:
            raise ConflictError("不可停用自己", detail={"code": ErrorCode.CONFLICT,
                                                    "reason": "cannot_deactivate_self", "resource": "cannot_deactivate_self"})
        u.is_active = payload.is_active
    await session.flush()
    audit_logger.info("app_user patch: actor=%s employee_no=%s changes=%s", actor.employee_no, u.employee_no,
                      payload.model_dump(exclude_none=True, mode="json"))
    return _out(u)
