"""SKU 工作站設置的版本、DSX session、擷取、工時表釘版 API（ADR-041 §3.5 修訂；契約 dsx-station-layout-contract.md）。

GET    /api/v2/skus/{sku_id}/layouts                          版本清單，新的在前（viewer）
GET    /api/v2/layouts/{layout_id}                            版本明細：區域與作業員（viewer）
POST   /api/v2/worksheets/{worksheet_id}/layout-sessions      請 DSX 開編輯或唯讀的 session（edit 要 analyst 且草稿版本，view viewer；ADR-047 D5）
DELETE /api/v2/worksheets/{worksheet_id}/layout-sessions/{session_id}  關閉 session（analyst、自己開的）
POST   /api/v2/worksheets/{worksheet_id}/layouts/capture      把 DSX session 目前的設置存成這份工時表的新版本並自動釘版（analyst、草稿、自己開的）
（廢止）POST／DELETE /skus/{sku_id}/layout-sessions…、POST /skus/{sku_id}/layouts/capture：回 410 `LAYOUT_MOVED`，一個 release 後移除
GET    /api/v2/worksheets/{worksheet_id}/layout               這份工時表釘住的版本（viewer；沒釘＝layout 為 null）
GET    /api/v2/worksheets/{worksheet_id}/layouts              這份工時表版本自己的設置版本清單（viewer；ADR-047）
POST   /api/v2/worksheets/{worksheet_id}/layout-version       改用另一版設置（草稿版本，analyst）

瀏覽器不直連 DSX 的 API（只有 iframe 載入 DSX 回的、且已確認和 DSX 同源的 `embed_url`）。DSX 的失敗分開回報：
整合沒開 503 `DSX_DISABLED`、連不到或回應看不懂 502 `DSX_UNREACHABLE`、場景未就緒 409 `DSX_NOT_READY`、
session 逾時（含不是自己開的、屬於別份工時表）409 `LAYOUT_SESSION_EXPIRED`、凍結版本 409 `CONFLICT`、唯讀 session 擷取 409 `LAYOUT_SESSION_READ_ONLY`。
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.auth.worksheet_access import worksheet_access
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import (
    BadGatewayError,
    ConflictError,
    GoneError,
    NotFoundError,
    RateLimitedError,
    ServiceUnavailableError,
    ValidationError,
)
from ddm_v2.schemas.v2.layout import (
    SESSION_ID_PATTERN,
    CaptureIn,
    CaptureOut,
    LayoutDetailOut,
    LayoutSessionIn,
    LayoutSessionOut,
    LayoutVersionListOut,
    LayoutVersionOut,
    LayoutZoneOut,
    RepinIn,
    RepinOut,
    WorksheetLayoutOut,
)
from ddm_v2.services.v2 import dsx_client
from ddm_v2.services.v2 import layout_service as svc
from ddm_v2.services.v2.access_rules import worksheet_not_found

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2", tags=["v2-layouts"])

_SESSION_ID = Path(pattern=SESSION_ID_PATTERN)


def _map(exc: Exception) -> Exception:
    if isinstance(exc, svc.SkuNotFound):
        return NotFoundError(f"SKU 不存在：{exc}", detail={"code": ErrorCode.NOT_FOUND, "resource": "sku"})
    if isinstance(exc, svc.WorksheetNotFound):
        return worksheet_not_found(str(exc))
    if isinstance(exc, svc.LayoutNotInWorksheet):
        # 對外和「不存在」同一形狀（不洩漏存在與否、不帶 id）；原因只寫 log
        logger.info("layout not in worksheet: %s reason=%s", exc, exc.reason)
        return NotFoundError("設置版本不存在", detail={"code": ErrorCode.LAYOUT_NOT_FOUND})
    if isinstance(exc, svc.LayoutNotFound):
        return NotFoundError("設置版本不存在", detail={"code": ErrorCode.LAYOUT_NOT_FOUND})
    if isinstance(exc, svc.NotEditable):
        return ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT})
    if isinstance(exc, svc.ViewNeedsVersion):
        return ValidationError("檢視歷史設置要指定哪一版", detail={"code": ErrorCode.VALIDATION_ERROR,
                                                              "field": "layout_version_id"})
    if isinstance(exc, svc.SessionReadOnly):
        return ConflictError("唯讀的 session 不能存成新版本", detail={"code": ErrorCode.LAYOUT_SESSION_READ_ONLY})
    if isinstance(exc, svc.TooManySessions):
        return RateLimitedError("同時開啟的 DSX 畫面太多，請先關閉不用的", detail={"code": ErrorCode.RATE_LIMITED})
    if isinstance(exc, svc.SessionExpired):
        return ConflictError("DSX 的 session 已逾時或已關閉", detail={"code": ErrorCode.LAYOUT_SESSION_EXPIRED})
    if isinstance(exc, svc.DsxDisabled):
        return ServiceUnavailableError("DSX 整合未開啟", detail={"code": ErrorCode.DSX_DISABLED})
    if isinstance(exc, dsx_client.DsxNotReady):
        return ConflictError("DSX 場景尚未就緒（請確認 3D 場景已載入）", detail={"code": ErrorCode.DSX_NOT_READY})
    if isinstance(exc, dsx_client.DsxUnreachable):
        logger.warning("DSX unreachable: %s", exc)
        return BadGatewayError("DSX 無法連線", detail={"code": ErrorCode.DSX_UNREACHABLE})
    if isinstance(exc, svc.DsxMisconfigured):
        logger.error("DSX misconfigured: %s", exc)
        return ServiceUnavailableError("DSX 設定不完整", detail={"code": ErrorCode.SERVICE_UNAVAILABLE})
    return exc


_DOMAIN = (
    svc.SkuNotFound, svc.WorksheetNotFound, svc.LayoutNotFound, svc.NotEditable, svc.ViewNeedsVersion,
    svc.SessionReadOnly, svc.SessionExpired, svc.TooManySessions, svc.DsxDisabled, svc.DsxMisconfigured,
    dsx_client.DsxNotReady, dsx_client.DsxUnreachable,
)


def _detail(v: Any, zones: list[Any]) -> LayoutDetailOut:
    return LayoutDetailOut(version=LayoutVersionOut(**svc.version_out(v)),
                           zones=[LayoutZoneOut(**svc.zone_out(z)) for z in zones])


async def _worksheet_layout_out(session: AsyncSession, worksheet_id: uuid.UUID) -> WorksheetLayoutOut:
    wl = await svc.worksheet_layout(session, worksheet_id)
    return WorksheetLayoutOut(
        worksheet_id=worksheet_id, sku_id=wl.sku_id, layout=_detail(wl.version, wl.zones) if wl.version else None,
        latest_version_id=wl.latest_version_id, is_latest=wl.is_latest)


@router.get("/skus/{sku_id}/layouts", response_model=LayoutVersionListOut)
async def list_layouts(
    sku_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(current_user),
) -> LayoutVersionListOut:
    # 只列看得到的：照所屬工時表版本過濾，孤兒（沒綁工時表版本）公開（S2）
    try:
        versions = await svc.list_versions(session, sku_id, viewer=user)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return LayoutVersionListOut(sku_id=sku_id, versions=[LayoutVersionOut(**svc.version_out(v)) for v in versions])


@router.get("/worksheets/{worksheet_id}/layouts", response_model=LayoutVersionListOut, dependencies=[Depends(worksheet_access)])
async def list_worksheet_layouts(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> LayoutVersionListOut:
    """這份工時表版本自己的設置版本（新到舊；別份工時表的不會出現；ADR-047 D1）。"""
    try:
        _, pv = await svc.worksheet_context(session, worksheet_id)
        versions = await svc.list_versions_of_worksheet(session, pv.id)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return LayoutVersionListOut(sku_id=pv.sku_id, versions=[LayoutVersionOut(**svc.version_out(v)) for v in versions])


@router.get("/layouts/{layout_id}", response_model=LayoutDetailOut)
async def get_layout(
    layout_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(current_user),
) -> LayoutDetailOut:
    try:
        v = await svc.get_version(session, layout_id)
        if not await svc.layout_visible(session, user, v):  # 照所屬工時表；無權＝不存在（S2）
            raise svc.LayoutNotFound(str(layout_id))
    except _DOMAIN as exc:
        raise _map(exc) from None
    return _detail(v, await svc.zones_of(session, layout_id))


@router.post("/worksheets/{worksheet_id}/layout-sessions", response_model=LayoutSessionOut, dependencies=[Depends(worksheet_access)])
async def open_layout_session(
    worksheet_id: uuid.UUID,
    payload: LayoutSessionIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(current_user),
) -> LayoutSessionOut:
    # 調整（edit）要 analyst；檢視歷史（view）viewer 即可
    if payload.mode == "edit":
        await _require_analyst(user)
    try:
        opened = await svc.open_session(session, worksheet_id, mode=payload.mode,
                                        layout_version_id=payload.layout_version_id, actor=user.employee_no)
    except _DOMAIN as exc:
        raise _map(exc) from None
    logger.info("layout session opened: ws=%s mode=%s by=%s", worksheet_id, payload.mode, user.employee_no)
    return LayoutSessionOut(session_id=opened.session_id, embed_url=opened.embed_url, mode=payload.mode,
                            base_version_id=opened.base_version_id)


async def _require_analyst(user: CurrentUser) -> None:
    # 重用既有角色檢查（與 require_role("analyst") 同一套階層）
    await require_role("analyst")(user)


@router.delete("/worksheets/{worksheet_id}/layout-sessions/{session_id}", status_code=204, dependencies=[Depends(worksheet_access)])
async def close_layout_session(
    worksheet_id: uuid.UUID,
    session_id: str = _SESSION_ID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> Response:
    try:
        await svc.close_session(session, worksheet_id, session_id, user.employee_no)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return Response(status_code=204)


@router.post("/worksheets/{worksheet_id}/layouts/capture", response_model=CaptureOut, dependencies=[Depends(worksheet_access)])
async def capture_layout(
    worksheet_id: uuid.UUID,
    payload: CaptureIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> CaptureOut:
    try:
        r = await svc.capture(session, worksheet_id, session_id=payload.session_id, actor=user.employee_no)
    except _DOMAIN as exc:
        raise _map(exc) from None
    logger.info("layout captured: ws=%s version=%s unchanged=%s by=%s", worksheet_id, r.version.version_no, r.unchanged,
                user.employee_no)
    return CaptureOut(detail=_detail(r.version, r.zones), unchanged=r.unchanged, repinned=r.repinned, based_on_latest=r.based_on_latest,
                      carried_assignments=r.carried, dropped_assignments=r.dropped)


# ── 廢止的 SKU 路徑（ADR-047 D5、ADR-011）：設置改以工時表版本為範圍，SKU 層級沒有對應的工時表可開／存。
# 保留一個 release 回 410 並指向新路徑；唯一消費者是同版部署的前端（已改用工時表路徑）。
def _moved(new_path: str) -> GoneError:
    return GoneError("此路徑已廢止，DSX 設置改以工時表為範圍",
                     detail={"code": ErrorCode.LAYOUT_MOVED, "use": new_path})


# 不收 body、路徑參數不驗格式：先查權限（analyst），之後一律 410（格式錯誤也是）
@router.post("/skus/{sku_id}/layout-sessions", deprecated=True, status_code=410)
async def open_layout_session_sku_moved(sku_id: str, _: CurrentUser = Depends(require_role("analyst"))) -> Response:
    raise _moved("/api/v2/worksheets/{worksheet_id}/layout-sessions")


@router.delete("/skus/{sku_id}/layout-sessions/{session_id}", deprecated=True, status_code=410)
async def close_layout_session_sku_moved(
    sku_id: str, session_id: str, _: CurrentUser = Depends(require_role("analyst")),
) -> Response:
    raise _moved("/api/v2/worksheets/{worksheet_id}/layout-sessions/{session_id}")


@router.post("/skus/{sku_id}/layouts/capture", deprecated=True, status_code=410)
async def capture_layout_sku_moved(sku_id: str, _: CurrentUser = Depends(require_role("analyst"))) -> Response:
    raise _moved("/api/v2/worksheets/{worksheet_id}/layouts/capture")


@router.get("/worksheets/{worksheet_id}/layout", response_model=WorksheetLayoutOut, dependencies=[Depends(worksheet_access)])
async def worksheet_layout(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> WorksheetLayoutOut:
    try:
        return await _worksheet_layout_out(session, worksheet_id)
    except _DOMAIN as exc:
        raise _map(exc) from None


@router.post("/worksheets/{worksheet_id}/layout-version", response_model=RepinOut, dependencies=[Depends(worksheet_access)])
async def repin_worksheet(
    worksheet_id: uuid.UUID,
    payload: RepinIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> RepinOut:
    try:
        r = await svc.repin(session, worksheet_id, payload.layout_version_id)
        out = await _worksheet_layout_out(session, worksheet_id)
    except _DOMAIN as exc:
        raise _map(exc) from None
    logger.info("worksheet re-pinned: ws=%s layout=%s unchanged=%s by=%s", worksheet_id, payload.layout_version_id,
                r.unchanged, user.employee_no)
    return RepinOut(layout=out, unchanged=r.unchanged, carried_assignments=r.carried, dropped_assignments=r.dropped)
