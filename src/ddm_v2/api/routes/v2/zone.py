"""區域類型、物件歸區 API（ADR-038 D5，W7a；ADR-041 §3.5 修訂）。

GET /api/v2/zone-categories                              區域類型：固定五種（viewer）
GET /api/v2/worksheets/{worksheet_id}/object-zones       這份工時表釘住的設置版本的物件歸區（viewer）
PUT /api/v2/worksheets/{worksheet_id}/object-zones       設定物件歸區；zone_id=null 取消（analyst）
GET /api/v2/worksheets/{worksheet_id}/objects            這份 WI 用到的物件與目前歸區（viewer）

區域在設置版本裡（見 layout.py），由 DSX 回報、使用者按「擷取目前設置」存成版本；這裡只管物件歸區。
歸區按設置版本記、可編輯；只能歸進這份工時表釘住的版本的區域。
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.auth.worksheet_access import worksheet_access
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError, ValidationError
from ddm_v2.models.v2.zone import SkuObjectZone
from ddm_v2.schemas.v2.zone import (
    DefaultFixtureIn,
    DefaultFixtureOut,
    ObjectZoneListOut,
    ObjectZonesIn,
    WorksheetObjectsOut,
    ZoneCategoryOut,
)
from ddm_v2.services.v2 import layout_service
from ddm_v2.services.v2 import zone_service as svc
from ddm_v2.services.v2.access_rules import worksheet_not_found

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2", tags=["v2-zones"])


def _map(exc: Exception) -> Exception:
    if isinstance(exc, layout_service.WorksheetNotFound):
        return worksheet_not_found(str(exc))
    if isinstance(exc, svc.SkuNotFound):
        return NotFoundError(
            f"worksheet 不存在：{exc}", detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet"})
    if isinstance(exc, layout_service.NotEditable):
        return ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT})
    if isinstance(exc, svc.NoLayout):
        return ConflictError("這個 SKU 還沒有工作站設置", detail={"code": ErrorCode.NO_LAYOUT})
    if isinstance(exc, svc.ZoneNotInLayout):
        return ValidationError("區域不在這份工時表使用的設置裡", detail={
            "code": ErrorCode.ZONE_NOT_IN_LAYOUT, "zone_ids": [str(i) for i in exc.ids[:200]]})
    if isinstance(exc, svc.ZoneKindMismatch):
        return ValidationError("物件的類別不能歸到這種區域", detail={
            "code": ErrorCode.ZONE_KIND_MISMATCH,
            "items": [{"vocab_item_id": str(v), "kind": k, "zone_type": z} for v, k, z in exc.items[:200]]})
    if isinstance(exc, svc.FixtureZoneInvalid):
        return ValidationError("預設治具必須是這份工時表使用的設置裡的治具區", detail={
            "code": ErrorCode.FIXTURE_ZONE_INVALID, "zone_id": str(exc)})
    if isinstance(exc, svc.VocabNotFound):
        return NotFoundError(
            "物件不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "vocab_item",
                                "vocab_item_ids": [str(i) for i in exc.ids[:200]]},
        )
    return exc


_DOMAIN = (svc.SkuNotFound, layout_service.WorksheetNotFound, layout_service.NotEditable, svc.NoLayout, svc.ZoneNotInLayout, svc.ZoneKindMismatch,
           svc.FixtureZoneInvalid, svc.VocabNotFound)


@router.get("/zone-categories", response_model=list[ZoneCategoryOut])
async def list_categories(
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> list[ZoneCategoryOut]:
    return [ZoneCategoryOut.model_validate(c, from_attributes=True) for c in await layout_service.list_categories(session)]


def _assignments_out(sku_id: uuid.UUID, layout_version_id: uuid.UUID | None,
                     rows: Sequence[SkuObjectZone]) -> ObjectZoneListOut:
    return ObjectZoneListOut(sku_id=sku_id, layout_version_id=layout_version_id, items=[
        {"vocab_item_id": r.vocab_item_id, "zone_id": r.zone_id,
         "object_point": layout_service.point_of(r.object_x, r.object_y, r.object_z),
         "assigned_by": r.assigned_by, "assigned_at": r.assigned_at}
        for r in rows
    ])


@router.get("/worksheets/{worksheet_id}/object-zones", response_model=ObjectZoneListOut, dependencies=[Depends(worksheet_access)])
async def list_object_zones(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> ObjectZoneListOut:
    try:
        sku_id, vid, rows = await svc.worksheet_object_zones(session, worksheet_id)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return _assignments_out(sku_id, vid, rows)


@router.put("/worksheets/{worksheet_id}/object-zones", response_model=ObjectZoneListOut, dependencies=[Depends(worksheet_access)])
async def set_object_zones(
    worksheet_id: uuid.UUID,
    payload: ObjectZonesIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> ObjectZoneListOut:
    try:
        sku_id, vid, rows = await svc.set_worksheet_object_zones(
            session, worksheet_id, [(i.vocab_item_id, i.zone_id) for i in payload.items], actor=user.employee_no
        )
    except _DOMAIN as exc:
        raise _map(exc) from None
    return _assignments_out(sku_id, vid, rows)


@router.get("/worksheets/{worksheet_id}/objects", response_model=WorksheetObjectsOut, dependencies=[Depends(worksheet_access)])
async def worksheet_objects(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> WorksheetObjectsOut:
    try:
        sku_id, vid, objs = await svc.worksheet_objects(session, worksheet_id)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return WorksheetObjectsOut(worksheet_id=worksheet_id, sku_id=sku_id, layout_version_id=vid, objects=objs)


@router.put("/worksheets/{worksheet_id}/default-fixture", response_model=DefaultFixtureOut, dependencies=[Depends(worksheet_access)])
async def set_default_fixture(
    worksheet_id: uuid.UUID,
    payload: DefaultFixtureIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> DefaultFixtureOut:
    """工時表的預設治具（ADR-043 D2）：釘住的版本有多個治具區時，零件在產品上（被組裝、CM 的目標物）的座標用它。`zone_id=null` 清掉。"""
    try:
        ws = await svc.set_default_fixture(session, worksheet_id, payload.zone_id, actor=user.employee_no)
    except _DOMAIN as exc:
        raise _map(exc) from None
    return DefaultFixtureOut(worksheet_id=ws.id, default_fixture_zone_id=ws.default_fixture_zone_id)
