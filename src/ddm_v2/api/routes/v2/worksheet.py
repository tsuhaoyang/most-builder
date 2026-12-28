"""v2 worksheet 持久化 API：存/讀整份 WI（寫 wi_rows + most_cycles + level_entries 到 PostgreSQL）。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError, ValidationError
from ddm_v2.most_engine import SequenceError
from ddm_v2.most_engine.rule_set_data import RuleSetIncomplete
from ddm_v2.schemas.v2.worksheet import (
    WiTextTranslationOut,
    WorksheetCloneIn,
    WorksheetCloneOut,
    WorksheetReadOut,
    WorksheetSaveIn,
)
from ddm_v2.services.v2 import worksheet_service as svc
from ddm_v2.services.v2.layout_service import LayoutNotFound
from ddm_v2.services.v2.row_records import RowIdTaken

router = APIRouter(prefix="/api/v2", tags=["v2-worksheet"])


@router.put("/worksheets/{worksheet_id}", response_model=WorksheetReadOut)
async def save_worksheet(worksheet_id: uuid.UUID, payload: WorksheetSaveIn, session: AsyncSession = Depends(get_db_session, scope="function"),
                         user: CurrentUser = Depends(require_role("analyst"))) -> WorksheetReadOut:
    try:
        result = await svc.save_worksheet(
            session, worksheet_id, payload, edited_by=user.employee_no
        )
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    except svc.RuleSetNotFound as e:
        msg = f"rule-set 不存在：{e}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "rule_set", "rule_set_code": str(e)})
    except svc.NotEditable as e:
        msg = str(e)
        raise ConflictError(msg, detail={"code": ErrorCode.CONFLICT})
    except RowIdTaken as e:
        # ADR-041 §3：新列的 id 已屬於別張工時表（處理紀錄以列 id 為鍵，不能借用）
        raise ConflictError(str(e), detail={"code": ErrorCode.ROW_ID_TAKEN,
                                            "row_ids": [str(i) for i in e.row_ids[:50]]}) from None
    except svc.SimoPairInvalid as e:
        compat = {"code": "SIMO_PAIR_INVALID", "message": str(e)}
        raise ValidationError(
            str(e),
            detail={**compat},
        )
    except RuleSetIncomplete as e:
        msg = str(e)
        raise ConflictError(msg, detail={"code": ErrorCode.RULE_SET_INCOMPLETE})
    except SequenceError as e:
        # `svc.RowSequenceError` 會多掛 seq_no／row_id（存檔迴圈裡指得出是哪一列）；
        # 其他 SequenceError 沒有這兩個屬性 → detail 僅含 code/message。
        # I1：engine e.code 動態讀取，不常數化、不碰 engine（ADR-034 §3）。
        # C4：detail={**compat} 結構化 spread，error.detail 仍含 code/message/seq_no/row_id。
        compat: dict = {"code": e.code, "message": str(e)}
        row_id = getattr(e, "row_id", None)
        if row_id is not None:
            compat["seq_no"] = getattr(e, "seq_no", None)
            compat["row_id"] = str(row_id)
        raise ValidationError(str(e), detail={**compat})
    return WorksheetReadOut(**result)


# ADR-019 Option A: read=viewer+ intentional; do NOT add ownership/created_by checks — see ADR-019
@router.get("/worksheets/{worksheet_id}", response_model=WorksheetReadOut)
async def read_worksheet(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"),
                         _: CurrentUser = Depends(current_user)) -> WorksheetReadOut:
    try:
        result = await svc.read_worksheet(session, worksheet_id)
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    return WorksheetReadOut(**result)


# ADR-019 Option A: read=viewer+ intentional; do NOT add ownership/created_by checks — see ADR-019
@router.get("/worksheets/{worksheet_id}/versions")
async def worksheet_versions(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"),
                             _: CurrentUser = Depends(current_user)) -> dict:
    try:
        return await svc.list_versions(session, worksheet_id)
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})


@router.post("/worksheets/{worksheet_id}/level/validate")
async def validate_worksheet_level(
    worksheet_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> dict:
    """R2b：對目前 worksheet revision 做 Level 驗證並 append validation run。"""
    from ddm_v2.services.v2.level_validation_service import validate_and_persist

    try:
        return await validate_and_persist(
            session, worksheet_id, trigger="interactive", actor=user.employee_no
        )
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    # ConflictError → main.py（LEVEL_POLICY_MISMATCH 等）


@router.post("/worksheets/{worksheet_id}/publish")
async def publish_worksheet(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"),
                            user: CurrentUser = Depends(require_role("approver"))) -> dict:
    try:
        return await svc.publish_worksheet(session, worksheet_id, actor=user.employee_no)
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    except svc.NotEditable as e:
        msg = str(e)
        raise ConflictError(msg, detail={"code": ErrorCode.CONFLICT})
    except svc.NotLatestOfLine as e:
        raise ConflictError(str(e), detail={
            "code": ErrorCode.WORKSHEET_NOT_LATEST,
            "latest_worksheet_id": str(e.latest_worksheet_id) if e.latest_worksheet_id else None,
            "latest_version_no": e.latest_version_no,
        }) from None
    # ConflictError / ValidationError → main.py（LEVEL_VALIDATION_* / LEVEL_POLICY_MISMATCH）


@router.post("/worksheets/{worksheet_id}/clone", response_model=WorksheetCloneOut)
async def clone_worksheet(worksheet_id: uuid.UUID, payload: WorksheetCloneIn | None = None,
                          session: AsyncSession = Depends(get_db_session, scope="function"),
                          user: CurrentUser = Depends(require_role("analyst"))) -> dict:  # dict 由 response_model 驗證
    mode = (payload or WorksheetCloneIn()).layout_mode  # 沒帶 body 或 layout_mode ＝ carry（加法，ADR-011）
    try:
        return await svc.clone_worksheet(session, worksheet_id, actor=user.employee_no, layout_mode=mode)
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    except LayoutNotFound:  # 來源釘的版本不見了（併發刪除等）：404 信封，不回 500
        raise NotFoundError("設置版本不存在", detail={"code": ErrorCode.LAYOUT_NOT_FOUND}) from None


@router.post("/worksheets/{worksheet_id}/retire")
async def retire_worksheet(worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"),
                           user: CurrentUser = Depends(require_role("admin"))) -> dict:
    try:
        return await svc.retire_worksheet(session, worksheet_id, actor=user.employee_no)
    except svc.WorksheetNotFound:
        msg = f"worksheet 不存在：{worksheet_id}"
        raise NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    except svc.NotEditable as e:
        msg = str(e)
        raise ConflictError(msg, detail={"code": ErrorCode.CONFLICT})


@router.get("/worksheets/{worksheet_id}/text-translations", response_model=list[WiTextTranslationOut])
async def worksheet_text_translations(
    worksheet_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> list[WiTextTranslationOut]:
    """這份工時表列上的作業名稱與子動作的譯文（翻譯記憶，ADR-040 D4 V5）：中文原文的英文、英文原文的中文
    （`target_lang`，ADR-040 D4 追記二）。只讀；翻譯由背景 worker 做，
    覆核在英文覆核分頁。還沒登記的句子不回（worker 下一輪會登記）。"""
    from sqlalchemy import select

    from ddm_v2.models.v2.worksheet import MostWorksheet, WiRow
    from ddm_v2.services.v2 import wi_text_translation_service as wt

    if await session.get(MostWorksheet, worksheet_id) is None:
        raise NotFoundError(f"worksheet 不存在：{worksheet_id}",
                            detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)})
    texts: list[str] = []
    for g, a in (await session.execute(
            select(WiRow.wi_group, WiRow.sub_activity).where(WiRow.worksheet_id == worksheet_id))).all():
        texts += [t for t in (g, a) if t]  # 中文原文查英文、英文原文查中文（翻譯記憶以原文為鍵）
    found = await wt.lookup(session, texts)
    return [WiTextTranslationOut(source_text=k, target_text=v.target_text, state=v.state,  # type: ignore[arg-type]
                                 target_lang=v.target_lang)  # type: ignore[arg-type]
            for k, v in sorted(found.items())]
