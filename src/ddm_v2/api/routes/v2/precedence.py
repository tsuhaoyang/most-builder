"""工序關係（明確前置圖）API（ADR-046）。

- GET  /worksheets/{id}/precedence         viewer+：線、group、atomic、畫面位置、revision_no
- PUT  /worksheets/{id}/precedence         analyst：整份取代（樂觀鎖、草稿限定）；寫入後 mode＝explicit
- PUT  /worksheets/{id}/precedence/layout  analyst：只存畫面位置（不 bump revision；草稿限定）
"""
from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError
from ddm_v2.schemas.v2.precedence import (
    PrecedenceLayoutOut,
    PrecedenceLayoutPut,
    PrecedenceOut,
    PrecedencePut,
)
from ddm_v2.services.v2 import precedence_service as svc
from ddm_v2.services.v2 import worksheet_service as ws_svc

router = APIRouter(prefix="/api/v2", tags=["v2-precedence"])


def _not_found(worksheet_id: uuid.UUID) -> NotFoundError:
    return NotFoundError(
        f"worksheet 不存在：{worksheet_id}",
        detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)},
    )


def _frozen(e: ws_svc.NotEditable) -> ConflictError:
    """固定訊息（不回內部狀態字串）；版本狀態放 detail.status 供前端判斷。"""
    m = re.search(r"版本狀態為 ([a-z_]+)", str(e))
    return ConflictError("版本已凍結，不可存（請另存新檔）",
                         detail={"code": ErrorCode.CONFLICT, "status": m.group(1) if m else None})


# ADR-019 Option A: read=viewer+ intentional; do NOT add ownership/created_by checks — see ADR-019
@router.get("/worksheets/{worksheet_id}/precedence", response_model=PrecedenceOut)
async def get_precedence(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> PrecedenceOut:
    try:
        return await svc.read_precedence(session, worksheet_id)
    except ws_svc.WorksheetNotFound:
        raise _not_found(worksheet_id) from None


@router.put("/worksheets/{worksheet_id}/precedence", response_model=PrecedenceOut)
async def put_precedence(
    worksheet_id: uuid.UUID,
    payload: PrecedencePut,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> PrecedenceOut:
    try:
        return await svc.replace_precedence(session, worksheet_id, payload, actor=user.employee_no)
    except ws_svc.WorksheetNotFound:
        raise _not_found(worksheet_id) from None
    except ws_svc.NotEditable as e:
        raise _frozen(e) from None
    # PrecedenceInvalid（422）／WorksheetRevisionConflict（409）→ error_handlers


@router.put("/worksheets/{worksheet_id}/precedence/layout", response_model=PrecedenceLayoutOut)
async def put_precedence_layout(
    worksheet_id: uuid.UUID,
    payload: PrecedenceLayoutPut,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> PrecedenceLayoutOut:
    try:
        layout = await svc.save_layout(session, worksheet_id, payload, actor=user.employee_no)
    except ws_svc.WorksheetNotFound:
        raise _not_found(worksheet_id) from None
    except ws_svc.NotEditable as e:
        raise _frozen(e) from None
    return PrecedenceLayoutOut(layout=layout)
