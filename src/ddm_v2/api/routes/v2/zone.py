"""區域、DSX 同步、物件歸區 API（ADR-038 D5，W7a；ADR-041 §3.5）。

GET    /api/v2/zone-categories                       區域類別：固定五種（viewer）
GET    /api/v2/skus/{sku_id}/zones                   SKU 的區域與最近一次同步（viewer）
POST   /api/v2/skus/{sku_id}/zones/sync              從 DSX 同步區域與作業員位置、存快照（analyst）
GET    /api/v2/skus/{sku_id}/object-zones            物件歸區（viewer）
PUT    /api/v2/skus/{sku_id}/object-zones            設定物件歸區；zone_id=null 取消（analyst）
GET    /api/v2/worksheets/{worksheet_id}/objects     這份 WI 用到的物件與目前歸區（viewer）

瀏覽器不直連 DSX（DSX 沒有認證）。DSX 的三種失敗分開回報：整合沒開 503 `DSX_DISABLED`、連不到或回應看不懂
502 `DSX_UNREACHABLE`、座標尚未就緒 409 `DSX_NOT_READY`；區域只由同步建立（ADR-041 §3.5）：原本的新增／修改／刪除區域、新增類別、DSX 物件清單端點已移除。
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import (
    BadGatewayError,
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from ddm_v2.models.v2.zone import SkuObjectZone
from ddm_v2.schemas.v2.zone import (
    MAX_ZONES_PER_SKU,
    ObjectZoneListOut,
    ObjectZonesIn,
    SyncOut,
    WorksheetObjectsOut,
    ZoneCategoryOut,
    ZoneListOut,
    ZoneOut,
)
from ddm_v2.services.v2 import dsx_client
from ddm_v2.services.v2 import zone_service as svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2", tags=["v2-zones"])


def _map(exc: Exception) -> Exception:
    if isinstance(exc, svc.SkuNotFound):
        return NotFoundError(f"SKU 不存在：{exc}", detail={"code": ErrorCode.NOT_FOUND, "resource": "sku"})
    if isinstance(exc, svc.ZoneNotFound):
        return NotFoundError(f"區域不存在：{exc}", detail={"code": ErrorCode.NOT_FOUND, "resource": "zone"})
    if isinstance(exc, svc.VocabNotFound):
        return NotFoundError(
            "物件不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "vocab_item",
                                "vocab_item_ids": [str(i) for i in exc.ids[:200]]},
        )
    if isinstance(exc, svc.ZoneNotInDsx):
        return ValidationError("這個區域 DSX 已無，不能再把物件歸進去", detail={
            "code": ErrorCode.ZONE_NOT_IN_DSX, "vocab_item_ids": [str(i) for i in exc.ids[:200]]})
    if isinstance(exc, svc.TooManyZones):
        return ValidationError(str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "max": MAX_ZONES_PER_SKU})
    if isinstance(exc, svc.DsxDisabled):
        return ServiceUnavailableError("DSX 整合未開啟", detail={"code": ErrorCode.DSX_DISABLED})
    if isinstance(exc, dsx_client.DsxNotReady):
        return ConflictError("DSX 座標尚未就緒（請確認 3D 場景已載入）", detail={"code": ErrorCode.DSX_NOT_READY})
    if isinstance(exc, dsx_client.DsxUnreachable):
        logger.warning("DSX unreachable: %s", exc)
        return BadGatewayError("DSX 無法連線", detail={"code": ErrorCode.DSX_UNREACHABLE})
    if isinstance(exc, svc.DsxMisconfigured):
        logger.error("DSX misconfigured: %s", exc)
        return ServiceUnavailableError("DSX 設定不完整", detail={"code": ErrorCode.SERVICE_UNAVAILABLE})
    return exc


_DOMAIN = (
    svc.SkuNotFound, svc.ZoneNotFound, svc.VocabNotFound, svc.ZoneNotInDsx, svc.TooManyZones, svc.DsxDisabled,
    svc.DsxMisconfigured,
)


# ── 類別 ────────────────────────────────────────────────────────────────────

@router.get("/zone-categories", response_model=list[ZoneCategoryOut])
async def list_categories(
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> list[ZoneCategoryOut]:
    return [ZoneCategoryOut.model_validate(c, from_attributes=True) for c in await svc.list_categories(session)]


@router.get("/skus/{sku_id}/zones", response_model=ZoneListOut)
async def list_zones(
    sku_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> ZoneListOut:
    try:
        zones, snap = await svc.list_zones(session, sku_id)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return ZoneListOut(
        sku_id=sku_id, zones=[ZoneOut(**svc.zone_out(z)) for z in zones],
        last_snapshot=svc.snapshot_out(snap) if snap else None,
    )


@router.post("/skus/{sku_id}/zones/sync", response_model=SyncOut)
async def sync_zones(
    sku_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> SyncOut:
    try:
        snap, previous, zones, changes = await svc.sync_from_dsx(session, sku_id, actor=user.employee_no)
    except (*_DOMAIN, dsx_client.DsxNotReady, dsx_client.DsxUnreachable) as exc:
        raise _map(exc) from None
    return SyncOut(
        snapshot=svc.snapshot_out(snap), previous_snapshot=svc.snapshot_out(previous) if previous else None,
        zones=[ZoneOut(**svc.zone_out(z)) for z in zones],
        added_zone_ids=changes.added, missing_zone_ids=changes.missing, removed_count=changes.removed,
    )


# ── 物件歸區 ────────────────────────────────────────────────────────────────

def _assignments_out(sku_id: uuid.UUID, rows: Sequence[SkuObjectZone]) -> ObjectZoneListOut:
    return ObjectZoneListOut(sku_id=sku_id, items=[
        {"vocab_item_id": r.vocab_item_id, "zone_id": r.zone_id,
         "object_point": svc.point_of(r.object_x, r.object_y, r.object_z),
         "assigned_by": r.assigned_by, "assigned_at": r.assigned_at}
        for r in rows
    ])


@router.get("/skus/{sku_id}/object-zones", response_model=ObjectZoneListOut)
async def list_object_zones(
    sku_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> ObjectZoneListOut:
    try:
        rows = await svc.list_object_zones(session, sku_id)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return _assignments_out(sku_id, rows)


@router.put("/skus/{sku_id}/object-zones", response_model=ObjectZoneListOut)
async def set_object_zones(
    sku_id: uuid.UUID,
    payload: ObjectZonesIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> ObjectZoneListOut:
    try:
        rows = await svc.set_object_zones(
            session, sku_id, [(i.vocab_item_id, i.zone_id) for i in payload.items], actor=user.employee_no
        )
    except _DOMAIN as exc:
        raise _map(exc) from None
    return _assignments_out(sku_id, rows)


@router.get("/worksheets/{worksheet_id}/objects", response_model=WorksheetObjectsOut)
async def worksheet_objects(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> WorksheetObjectsOut:
    try:
        sku_id, objs = await svc.worksheet_objects(session, worksheet_id)
    except svc.SkuNotFound:
        raise NotFoundError(
            f"worksheet 不存在：{worksheet_id}",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)},
        ) from None
    return WorksheetObjectsOut(worksheet_id=worksheet_id, sku_id=sku_id, objects=objs)
