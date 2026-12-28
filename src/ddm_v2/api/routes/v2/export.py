"""v2 匯出 API：WI 1128 預覽 / Excel / LB csv / LB API 接口。

依據 system-architecture-v2 §8.1。
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user
from ddm_v2.auth.worksheet_access import worksheet_access
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError, ValidationError
from ddm_v2.most_engine import SequenceError
from ddm_v2.most_engine.rule_set_data import RuleSetIncomplete
from ddm_v2.schemas.v2.worksheet import WorksheetSaveIn
from ddm_v2.services.v2 import export_service as exp
from ddm_v2.services.v2 import worksheet_service as wsvc
from ddm_v2.services.v2.access_rules import worksheet_not_found

router = APIRouter(prefix="/api/v2", tags=["v2-export"])




# 讀取＝viewer+，可見範圍由 `worksheet_access` 守門（ADR-047 D4；ADR-019 追記）：別人的草稿回 404
@router.get("/worksheets/{worksheet_id}/export/wi-preview", dependencies=[Depends(worksheet_access)])
async def wi_preview(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(current_user)) -> dict:
    try:
        return await exp.wi_preview(session, worksheet_id)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)


# 讀取＝viewer+，可見範圍由 `worksheet_access` 守門（ADR-047 D4；ADR-019 追記）：別人的草稿回 404
@router.get("/worksheets/{worksheet_id}/export/excel", dependencies=[Depends(worksheet_access)])
async def export_excel(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(current_user)) -> Response:
    try:
        data = await exp.to_excel_bytes(session, worksheet_id)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="WI_{worksheet_id}.xlsx"'},
    )


# 讀取＝viewer+，可見範圍由 `worksheet_access` 守門（ADR-047 D4；ADR-019 追記）：別人的草稿回 404
@router.get("/worksheets/{worksheet_id}/export/lb-csv", dependencies=[Depends(worksheet_access)])
async def export_lb_csv(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(current_user)) -> Response:
    try:
        text = await exp.to_lb_csv(session, worksheet_id)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)
    return Response(
        content="﻿" + text,  # BOM 讓 Excel 開 CSV 不亂碼
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="LB_{worksheet_id}.csv"'},
    )


@router.post("/worksheets/{worksheet_id}/export/lb-api", dependencies=[Depends(worksheet_access)])
async def export_lb_api(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(current_user)) -> dict:
    try:
        return await exp.lb_api_payload(session, worksheet_id)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)


# 讀取＝viewer+，可見範圍由 `worksheet_access` 守門（ADR-047 D4）。lb-report 永遠回報告（不擋），含 E/W（Spec §8.2）
@router.get("/worksheets/{worksheet_id}/export/lb-report", dependencies=[Depends(worksheet_access)])
async def export_lb_report(worksheet_id: uuid.UUID, include_tasks: bool = False, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(current_user)) -> dict:
    try:
        return await exp.lb_export_report(session, worksheet_id, include_tasks=include_tasks)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)


# 讀取＝viewer+，守門同 lb-report（ADR-047 D4）。未存檔 dry-run 預覽（ADR-035 D10 B3）
@router.post("/worksheets/{worksheet_id}/export/lb-report/preview", dependencies=[Depends(worksheet_access)])
async def export_lb_report_preview(
    worksheet_id: uuid.UUID,
    payload: WorksheetSaveIn,
    include_tasks: bool = False,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> dict:
    try:
        return await exp.lb_preview_report(session, worksheet_id, payload, include_tasks=include_tasks)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)
    except wsvc.RuleSetNotFound as e:
        raise NotFoundError(f"rule-set 不存在：{e}", detail={"code": ErrorCode.NOT_FOUND, "resource": "rule_set", "rule_set_code": str(e)})
    except wsvc.SimoPairInvalid as e:
        raise ValidationError(str(e), detail={"code": "SIMO_PAIR_INVALID", "message": str(e)})
    except RuleSetIncomplete as e:
        raise ConflictError(str(e), detail={"code": ErrorCode.RULE_SET_INCOMPLETE})
    except SequenceError as e:
        # 與 PUT /worksheets/{id} 相同映射（ADR-034 §3；I1 engine 動態碼）
        compat: dict = {"code": e.code, "message": str(e)}
        row_id = getattr(e, "row_id", None)
        if row_id is not None:
            compat["seq_no"] = getattr(e, "seq_no", None)
            compat["row_id"] = str(row_id)
        raise ValidationError(str(e), detail={**compat})


# 讀取＝viewer+，可見範圍由 `worksheet_access` 守門（ADR-047 D4；ADR-019 追記）：別人的草稿回 404
@router.get("/worksheets/{worksheet_id}/export/report.xlsx", dependencies=[Depends(worksheet_access)])
async def export_report_xlsx(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(current_user)) -> Response:
    try:
        data = await exp.to_report_xlsx_bytes(session, worksheet_id)
    except wsvc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="MOST_Report_{worksheet_id}.xlsx"'},
    )
