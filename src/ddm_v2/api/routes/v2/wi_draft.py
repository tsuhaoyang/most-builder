"""工作區編輯區 API（ADR-038 D2／D3，W1）。全部需要 analyst 以上（寫入工時表的同一門檻）。

GET    /api/v2/worksheets/{worksheet_id}/drafts          列出編輯區
POST   /api/v2/worksheets/{worksheet_id}/drafts          新增手動草稿列
PATCH  /api/v2/worksheet-drafts/{draft_id}               修改一列（回到 pending）
DELETE /api/v2/worksheet-drafts/{draft_id}               刪除一列（已寫入的不能刪）
POST   /api/v2/worksheets/{worksheet_id}/drafts/from-sentence  單句解析（AI 或規則）→ 同一組草稿（W3）
POST   /api/v2/worksheets/{worksheet_id}/drafts/blank-from-import  沒有草稿的 Excel 列 → 空白草稿（W5）
GET    /api/v2/worksheets/{worksheet_id}/drafts/objects  草稿用到的物件與歸區（ADR-040 V3 物件歸區子步驟）
POST   /api/v2/worksheets/{worksheet_id}/drafts/compute-distances  算待確認草稿的 A、B 並填入（V3 計算子步驟）
GET    /api/v2/worksheets/{worksheet_id}/work-rows       步驟 4 統一列表（已寫入的列＋草稿，帶處理紀錄與檢查）
POST   /api/v2/worksheets/{worksheet_id}/work-rows/confirm  確認全部未確認的列並寫入工時表（ADR-041 §1）
GET    /api/v2/worksheets/{worksheet_id}/rows/{row_id}/events  一列的處理紀錄
POST   /api/v2/worksheets/{worksheet_id}/rows/{row_id}/review  「已核對」：不認得的代碼人看過了（不必改內容）
POST   /api/v2/worksheets/{worksheet_id}/rows/{row_id}/dismiss-hint  「略過」提示（ADR-049 A4、2026-12-31 追記）
POST   /api/v2/worksheets/{worksheet_id}/rows/{row_id}/adopt-object-count  採用「這一句做 N 次」，同一句同一物件的列一起改

寫入檢查（W3，ADR-037 D3）：解析出的草稿不完整、而且 cycle 沒被人補過 → 「確認全部」回 409 `ROWS_BLOCKED`（`parse_incomplete`）；`DRAFT_INCOMPLETE` 只在寫入當下的第二道檢查才會出現。
過期（ADR-037 D5）：寫入時的草稿若工時表改綁規則版本、或來源 Excel 列變了 → 409 `DRAFT_STALE`，
這次寫入作廢，那些草稿退回待確認並記原因。
"""
from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, require_role
from ddm_v2.auth.worksheet_access import WorksheetAccess, draft_access, worksheet_access
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError, ServiceUnavailableError, ValidationError
from ddm_v2.most_engine import SequenceError
from ddm_v2.most_engine.rule_set_data import RuleSetIncomplete
from ddm_v2.schemas.v2.wi_draft import (
    DraftComputeIn,
    DraftComputeOut,
    DraftComputeRowOut,
    DraftObjectOut,
    DraftObjectsOut,
    NotSameIn,
    ObjectCountAdoptIn,
    ObjectCountPlanOut,
    RowDismissIn,
    RowEventsOut,
    RowReviewOut,
    WiDraftBlankFromImportIn,
    WiDraftCommitOut,
    WiDraftCreateIn,
    WiDraftDegradeReason,
    WiDraftFromSentenceIn,
    WiDraftFromSentenceOut,
    WiDraftListOut,
    WiDraftOut,
    WiDraftParseInfo,
    WiDraftPatchIn,
    WorkRowsConfirmIn,
    WorkRowsOut,
)
from ddm_v2.services.v2 import draft_distance_service as dd_svc
from ddm_v2.services.v2 import synonym_service as syn_svc
from ddm_v2.services.v2 import wi_ai_service
from ddm_v2.services.v2 import wi_draft_service as svc
from ddm_v2.services.v2 import work_rows_service as wr
from ddm_v2.services.v2.access_rules import can_see_drafts, worksheet_not_found
from ddm_v2.services.v2.worksheet_service import NotEditable, RuleSetNotFound, WorksheetNotFound

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2", tags=["v2-worksheet-drafts"])




def _not_found_draft(ids: str) -> NotFoundError:
    return NotFoundError(
        f"草稿列不存在：{ids}", detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet_draft"}
    )


MAX_REPORTED_DRAFTS = 200


async def _draft_outs(session: AsyncSession, drafts: list) -> list[WiDraftOut]:
    """草稿 → 回應，帶上原話與上傳檔列號（v2_0064）。"""
    sources = await svc.draft_source_texts(session, drafts)
    out = []
    for d in drafts:
        o = WiDraftOut.model_validate(d, from_attributes=True)
        o.source_text, o.source_row_no = sources[d.id].text, sources[d.id].row_no
        out.append(o)
    return out


def _degrade_reason(provenance: dict) -> WiDraftDegradeReason | None:
    err = provenance.get("ai_error")
    if not isinstance(err, dict) or not isinstance(err.get("error_kind"), str):
        return None
    code = err.get("upstream_code")
    return WiDraftDegradeReason(error_kind=err["error_kind"], upstream_code=code if isinstance(code, str) else None)


def _incomplete(exc: svc.DraftIncomplete) -> ConflictError:
    return ConflictError(
        str(exc),
        detail={
            "code": ErrorCode.DRAFT_INCOMPLETE,
            "incomplete_count": len(exc.draft_ids),
            "draft_ids": [str(i) for i in exc.draft_ids[:MAX_REPORTED_DRAFTS]],
        },
    )


def _map_common(exc: Exception, worksheet_id: uuid.UUID | str | None = None) -> Exception:
    if isinstance(exc, WorksheetNotFound):
        return worksheet_not_found(worksheet_id or str(exc))
    if isinstance(exc, svc.DraftNotFound):
        return _not_found_draft(str(exc))
    if isinstance(exc, (NotEditable, svc.DraftStateConflict)):
        return ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT})
    return exc

async def _commit_error(exc: Exception, session: AsyncSession, worksheet_id: uuid.UUID, actor: str) -> Exception:
    """寫入工時表（commit／確認全部）的例外 → API 錯誤。不認得的回傳原例外（由呼叫端重拋）。"""
    if isinstance(exc, (WorksheetNotFound, NotEditable)):
        return _map_common(exc, worksheet_id)
    if isinstance(exc, svc.NothingToCommit):
        return ValidationError(
            "編輯區沒有未寫入的列可確認", detail={"code": ErrorCode.VALIDATION_ERROR, "field": "status"}
        )
    if isinstance(exc, svc.DraftIncomplete):
        return _incomplete(exc)
    if isinstance(exc, svc.DraftsStale):
        # 本交易（含 revision 遞增）作廢；另開交易把過期的草稿退回待確認，讓使用者看得到原因
        await session.rollback()
        stale = await svc.mark_stale_drafts(session, worksheet_id, actor=actor)
        await session.commit()
        if not stale:
            # 兩次交易之間別人已處理（例：重新確認）：沒有可回報的過期列，請使用者重試
            return ConflictError("編輯區剛被更新，請重新載入後再寫入", detail={"code": ErrorCode.CONFLICT})
        items = sorted(stale.items(), key=lambda kv: str(kv[0]))
        return ConflictError(
            f"{len(stale)} 列草稿已過期，已退回待確認",
            detail={
                "code": ErrorCode.DRAFT_STALE,
                "stale_count": len(stale),
                "drafts": [{"draft_id": str(k), "reason": v} for k, v in items[:MAX_REPORTED_DRAFTS]],
            },
        )
    if isinstance(exc, svc.DraftContentInvalid):
        return ValidationError(str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "draft_id": str(exc.draft_id)})
    if isinstance(exc, svc.DraftComputeError):
        # 引擎的 code 原樣帶出（ADR-034 §3：engine code 動態讀取）；row 定位改用草稿 id
        cause = exc.cause
        return ValidationError(
            str(cause),
            detail={"code": getattr(cause, "code", ErrorCode.VALIDATION_ERROR), "message": str(cause),
                    "draft_id": str(exc.draft_id)},
        )
    if isinstance(exc, RuleSetNotFound):
        return NotFoundError(
            f"rule-set 不存在：{exc}",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "rule_set", "rule_set_code": str(exc)},
        )
    if isinstance(exc, RuleSetIncomplete):
        return ConflictError(str(exc), detail={"code": ErrorCode.RULE_SET_INCOMPLETE})
    if isinstance(exc, (svc.DraftNotFound, svc.DraftStateConflict)):
        return _map_common(exc, worksheet_id)
    if isinstance(exc, SequenceError):
        compat: dict = {"code": exc.code, "message": str(exc)}
        row_id = getattr(exc, "row_id", None)
        if row_id is not None:
            compat["seq_no"] = getattr(exc, "seq_no", None)
            compat["row_id"] = str(row_id)
        return ValidationError(str(exc), detail={**compat})
    return exc



@router.get("/worksheets/{worksheet_id}/drafts", response_model=WiDraftListOut, dependencies=[Depends(worksheet_access)])
async def list_drafts(
    worksheet_id: uuid.UUID,
    access: WorksheetAccess = Depends(worksheet_access),
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WiDraftListOut:
    """編輯區草稿是個人暫存：只有擁有者與 approver／admin 讀得到；其他人（例：核准後的工時表）回空清單。"""
    if not can_see_drafts(user, access.owner_employee_no):
        return WiDraftListOut(worksheet_id=worksheet_id, items=[])
    try:
        drafts = await svc.list_drafts(session, worksheet_id)
    except WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    return WiDraftListOut(worksheet_id=worksheet_id, items=await _draft_outs(session, drafts))


@router.post("/worksheets/{worksheet_id}/drafts", response_model=WiDraftListOut, status_code=201, dependencies=[Depends(worksheet_access)])
async def create_drafts(
    worksheet_id: uuid.UUID,
    payload: WiDraftCreateIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WiDraftListOut:
    try:
        drafts = await svc.add_drafts(session, worksheet_id, payload.items, source="manual", actor=user.employee_no)
    except (WorksheetNotFound, NotEditable) as exc:
        raise _map_common(exc, worksheet_id) from None
    except svc.TooManyDrafts as exc:
        raise ValidationError(
            str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "field": "items",
                              "max": svc.MAX_DRAFTS_PER_WORKSHEET}
        ) from None
    return WiDraftListOut(worksheet_id=worksheet_id, items=await _draft_outs(session, drafts))


@router.patch("/worksheet-drafts/{draft_id}", response_model=WiDraftOut, dependencies=[Depends(draft_access)])
async def patch_draft(
    draft_id: uuid.UUID,
    payload: WiDraftPatchIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WiDraftOut:
    try:
        draft = await svc.patch_draft(session, draft_id, payload.content, actor=user.employee_no,
                                      distances_seen=payload.distances_seen)
    except (WorksheetNotFound, svc.DraftNotFound, NotEditable, svc.DraftStateConflict) as exc:
        raise _map_common(exc) from None
    return (await _draft_outs(session, [draft]))[0]


@router.delete("/worksheet-drafts/{draft_id}", status_code=204, dependencies=[Depends(draft_access)])
async def delete_draft(
    draft_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> Response:
    try:
        await svc.delete_draft(session, draft_id, actor=user.employee_no)
    except (WorksheetNotFound, svc.DraftNotFound, NotEditable, svc.DraftStateConflict) as exc:
        raise _map_common(exc) from None
    return Response(status_code=204)


@router.post(
    "/worksheets/{worksheet_id}/drafts/from-sentence", response_model=WiDraftFromSentenceOut, status_code=201, dependencies=[Depends(worksheet_access)]
)
async def drafts_from_sentence(
    worksheet_id: uuid.UUID,
    payload: WiDraftFromSentenceIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WiDraftFromSentenceOut:
    """單句 WI → 解析 → 同一組草稿（ADR-038 D2 情境 2）。規則版本用工時表的（ADR-037 D3：目標 worksheet 的 rule-set）。

    外部 AI 依開關與設定（`wi_ai_service.external_for`，與 nl-draft 同一套）；失敗降級為規則解析，草稿照樣進編輯區，
    來源標 rule_based。外部路徑會在呼叫前 commit（ADR-037 D8），所以這裡在那之前只讀不寫。
    """
    try:
        ws = await svc.get_editable_worksheet(session, worksheet_id)
        await svc.assert_room_for(session, worksheet_id)
        code = await svc.target_rule_set_code(session, ws)
    except (WorksheetNotFound, NotEditable) as exc:
        raise _map_common(exc, worksheet_id) from None
    except svc.TooManyDrafts as exc:
        raise ValidationError(
            str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "field": "items", "max": svc.MAX_DRAFTS_PER_WORKSHEET}
        ) from None
    except RuleSetNotFound as exc:
        raise NotFoundError(
            f"rule-set 不存在：{exc}", detail={"code": ErrorCode.NOT_FOUND, "resource": "rule_set"}
        ) from None
    external = await wi_ai_service.external_for(
        session, is_analyst=user.has("analyst"), actor=user.employee_no, worksheet_id=worksheet_id, known_hand=payload.hand
    )
    try:
        result, _legacy = await wi_ai_service.parse_interactive(
            session,
            text=payload.text,
            rule_set_code=code,
            created_by=user.employee_no,
            worksheet_id=worksheet_id,
            external=external,
        )
    except syn_svc.RuleSetNotFound:
        raise NotFoundError(
            f"rule-set 不存在：{code}", detail={"code": ErrorCode.NOT_FOUND, "resource": "rule_set", "rule_set_code": code}
        ) from None
    except RuntimeError as exc:
        # bundle 未 seed 等設定錯誤：原文只進 log，不回給使用者
        logger.error("from-sentence parse unavailable: %s", exc)
        raise ServiceUnavailableError(
            "解析服務暫時無法使用", detail={"code": ErrorCode.SERVICE_UNAVAILABLE}
        ) from exc
    status = wi_ai_service.ai_status_of(result.provenance)
    try:
        drafts = await svc.add_parsed_drafts(
            session,
            worksheet_id,
            result,
            text=payload.text,
            hand=payload.hand,
            wi_group=payload.wi_group,
            ai_status=status,
            actor=user.employee_no,
        )
    except (WorksheetNotFound, NotEditable) as exc:
        raise _map_common(exc, worksheet_id) from None
    except svc.TooManyDrafts as exc:
        raise ValidationError(
            str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "field": "items", "max": svc.MAX_DRAFTS_PER_WORKSHEET}
        ) from None
    return WiDraftFromSentenceOut(
        worksheet_id=worksheet_id,
        group_key=drafts[0].group_key,
        items=await _draft_outs(session, drafts),
        ai=WiDraftParseInfo(
            run_id=uuid.UUID(result.run_id) if result.run_id else None,
            status=status,  # type: ignore[arg-type]
            reason=_degrade_reason(result.provenance),
            routing_status=result.routing_status,
            routing_reasons=list(result.routing_reasons),
        ),
    )


@router.post("/worksheets/{worksheet_id}/drafts/blank-from-import", response_model=WiDraftListOut, status_code=201, dependencies=[Depends(worksheet_access)])
async def blank_drafts_from_import(
    worksheet_id: uuid.UUID,
    payload: WiDraftBlankFromImportIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WiDraftListOut:
    """沒有產生草稿的 Excel 列建空白草稿（ADR-038 W5）：帶出處、佔位 cycle、要人補齊才能確認；已有草稿的列跳過。"""
    try:
        await svc.get_editable_worksheet(session, worksheet_id)
        drafts = await svc.add_blank_import_drafts(session, worksheet_id, payload.import_row_ids, actor=user.employee_no,
                                                 user=user)
    except (WorksheetNotFound, NotEditable) as exc:
        raise _map_common(exc, worksheet_id) from None
    except svc.ImportRowsNotFound as exc:
        raise NotFoundError(
            "匯入列不存在或不屬於這份工時表",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "import_row", "import_row_ids": [str(i) for i in exc.ids[:200]]},
        ) from None
    except svc.TooManyDrafts as exc:
        raise ValidationError(
            str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "field": "items", "max": svc.MAX_DRAFTS_PER_WORKSHEET}
        ) from None
    return WiDraftListOut(worksheet_id=worksheet_id, items=await _draft_outs(session, drafts))


# ════════ 步驟 1 子步驟：物件歸區與計算（ADR-040 D1，V3）════════


@router.get("/worksheets/{worksheet_id}/drafts/objects", response_model=DraftObjectsOut, dependencies=[Depends(worksheet_access)])
async def draft_objects(
    worksheet_id: uuid.UUID,
    access: WorksheetAccess = Depends(worksheet_access),
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> DraftObjectsOut:
    """物件清單來自未確認草稿：非擁有者且非 approver／admin 拿到空清單（與 drafts 同規則）。"""
    try:
        r = await dd_svc.draft_objects(session, worksheet_id, include_drafts=can_see_drafts(user, access.owner_employee_no))
    except dd_svc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    return DraftObjectsOut(worksheet_id=worksheet_id, sku_id=r["sku_id"],
                           objects=[DraftObjectOut(**o) for o in r["objects"]],
                           drafts_without_object=r["drafts_without_object"],
                           fixture_zone_ids=r["fixture_zone_ids"], default_fixture_zone_id=r["default_fixture_zone_id"])


@router.post("/worksheets/{worksheet_id}/drafts/objects/not-same", response_model=NotSameIn, dependencies=[Depends(worksheet_access)])
async def mark_objects_not_same(
    worksheet_id: uuid.UUID,
    payload: NotSameIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> NotSameIn:
    """相似提示按「不是同一個」：這個 SKU 不再提示這一對（ADR-043 D5）。

    草稿版本限定（先鎖工時表、再鎖 SKU）；兩個物件都要是未刪除的正式詞彙或這個 SKU 的候選，且不相同。記稽核。"""
    from ddm_v2.models.v2.vocab import WorkVocabItem
    from ddm_v2.services.v2 import layout_service as ls
    from ddm_v2.services.v2 import object_carry
    from ddm_v2.services.v2.audit_service import log_audit

    try:
        _ws, pv = await ls.worksheet_context(session, worksheet_id, lock=True)
    except ls.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    if pv.status != "draft":
        raise ConflictError(f"版本狀態為 {pv.status}，已凍結不可修改", detail={"code": ErrorCode.CONFLICT})
    ids = {payload.vocab_item_id, payload.other_vocab_item_id}
    found = set((await session.execute(select(WorkVocabItem.id).where(
        WorkVocabItem.id.in_(ids), WorkVocabItem.deleted_at.is_(None),
        (WorkVocabItem.status == "active") | (WorkVocabItem.candidate_sku_id == pv.sku_id)))).scalars())
    if len(ids) != 2 or found != ids:
        raise ValidationError("物件不存在、不屬於這個 SKU，或兩個相同",
                              detail={"code": ErrorCode.VALIDATION_ERROR, "field": "other_vocab_item_id"})
    await object_carry.mark_not_same(session, pv.sku_id, payload.vocab_item_id, payload.other_vocab_item_id)
    await log_audit(session, entity_type="process_version", entity_id=pv.id, action="objects_not_same",
                    from_status=None, to_status=None, actor=user.employee_no,
                    payload={"worksheet_id": str(worksheet_id), "vocab_item_ids": sorted(str(i) for i in ids)})
    return payload


@router.post("/worksheets/{worksheet_id}/drafts/compute-distances", response_model=DraftComputeOut, dependencies=[Depends(worksheet_access)])
async def compute_draft_distances(
    worksheet_id: uuid.UUID,
    payload: DraftComputeIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> DraftComputeOut:
    """只由 MOST 算（不呼叫 AI）：用區域座標填 A、用高度門檻建議 B。只動待確認的草稿；人填的格位保留。"""
    try:
        rows = await dd_svc.compute_draft_distances(session, worksheet_id, actor=user.employee_no,
                                                    draft_ids=payload.draft_ids)
    except dd_svc.WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    except dd_svc.NotEditable as exc:
        raise ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT}) from None
    return DraftComputeOut(worksheet_id=worksheet_id, rows=[DraftComputeRowOut(**r) for r in rows])


# ════════ 步驟 4 統一列表與一次確認（ADR-041 §2.6、§3.4，F2）════════


@router.get("/worksheets/{worksheet_id}/work-rows", response_model=WorkRowsOut, dependencies=[Depends(worksheet_access)])
async def list_work_rows(
    worksheet_id: uuid.UUID,
    access: WorksheetAccess = Depends(worksheet_access),
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WorkRowsOut:
    """已寫入的工時表列＋未寫入的草稿（接在表尾），每列帶處理紀錄與檢查（讀取時算，不存）。
    analyst 以上（ADR-038：編輯區對 viewer 不開放）。草稿只給擁有者與 approver／admin，其他人只拿已寫入的列。"""
    try:
        out = await wr.list_work_rows(session, worksheet_id,
                                      include_drafts=can_see_drafts(user, access.owner_employee_no))
    except WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    return WorkRowsOut.model_validate(out)


@router.post("/worksheets/{worksheet_id}/work-rows/confirm", response_model=WiDraftCommitOut, dependencies=[Depends(worksheet_access)])
async def confirm_work_rows(
    worksheet_id: uuid.UUID,
    payload: WorkRowsConfirmIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> WiDraftCommitOut:
    """確認全部未確認的列並寫入工時表（ADR-041 §1 只確認一次）。計算過期的先自動重算；
    有「擋下」的檢查 → 409 `ROWS_BLOCKED`（列出列與代碼，整筆不做）。其他錯誤見 `_commit_error`。"""
    try:
        out, drafts = await wr.confirm_all(session, worksheet_id, base_revision=payload.base_revision,
                                           actor=user.employee_no)
    except wr.RowsBlocked as exc:
        raise ConflictError(
            str(exc),
            detail={"code": ErrorCode.ROWS_BLOCKED, "blocked_count": len(exc.rows),
                    "rows": [{"row_id": str(r), "codes": codes} for r, codes in exc.rows[:MAX_REPORTED_DRAFTS]]},
        ) from None
    except Exception as exc:  # noqa: BLE001  逐類對應見 _commit_error
        mapped = await _commit_error(exc, session, worksheet_id, user.employee_no)
        if mapped is exc:
            raise
        raise mapped from None
    return WiDraftCommitOut(
        worksheet_id=worksheet_id,
        revision_no=int(out["revision_no"]),
        committed=await _draft_outs(session, drafts),
    )


@router.post("/worksheets/{worksheet_id}/rows/{row_id}/review", response_model=RowReviewOut, dependencies=[Depends(worksheet_access)])
async def review_row(
    worksheet_id: uuid.UUID,
    row_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> RowReviewOut:
    """「已核對」：人看過這一列 AI 解析出的不認得代碼、確認沒問題（不必改內容）。只有草稿、且帶 `ai_unknown_code`
    提示的列可以核對；記一筆人工處理，之後「確認全部」不再因這個提示擋下。重複核對不會重複記（`recorded=false`）。"""
    try:
        recorded = await wr.review_ai_unknown_code(session, worksheet_id, row_id, actor=user.employee_no)
    except WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    except wr.RowNotFound:
        raise NotFoundError("列不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "row",
                                               "row_id": str(row_id)}) from None
    except (NotEditable, svc.DraftStateConflict, wr.NothingToReview) as exc:
        raise ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT}) from None
    return RowReviewOut(row_id=row_id, recorded=recorded)


@router.post("/worksheets/{worksheet_id}/rows/{row_id}/dismiss-hint", response_model=RowReviewOut,
             dependencies=[Depends(worksheet_access)])
async def dismiss_row_hint(
    worksheet_id: uuid.UUID,
    row_id: uuid.UUID,
    body: RowDismissIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> RowReviewOut:
    """「略過」提示（ADR-049 A4、2026-12-31 追記）：`repeat_suggestion`（用工具鎖 N 顆的重複建議）、`object_count`
    （句子寫了數量，這一列的次數可能少算）或 `multi_pickup`（選了「拿取(收集)」；手動新增的草稿也可以）。記進這一列的解析快照，之後不再顯示；不改內容、不算人改過。重複略過不會重複記（`recorded=false`）。"""
    try:
        recorded = await wr.dismiss_hint(session, worksheet_id, row_id, body.code, actor=user.employee_no)
    except WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    except wr.RowNotFound:
        raise NotFoundError("列不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "row",
                                               "row_id": str(row_id)}) from None
    except (NotEditable, svc.DraftStateConflict) as exc:
        raise ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT}) from None
    return RowReviewOut(row_id=row_id, recorded=recorded)


@router.post("/worksheets/{worksheet_id}/rows/{row_id}/adopt-object-count", response_model=ObjectCountPlanOut,
             dependencies=[Depends(worksheet_access)])
async def adopt_object_count(
    worksheet_id: uuid.UUID,
    row_id: uuid.UUID,
    body: ObjectCountAdoptIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> ObjectCountPlanOut:
    """採用「這一句做 N 次」（ADR-049 2026-12-31 追記）：這一列與同一次解析中同一個物件的草稿列一起改成 N 次，全成或全不成。

    只有清單上這一列帶 `object_count_plan` 時才能採用（條件見 `services/v2/object_count_plan.py`）；拿工具、鎖附、別的物件與認不出物件的列
    不改，回應逐列說明原因。現在不能採用、凍結版本，或會改的列和 `expected_row_ids` 不同 → 409。"""
    try:
        plan = await wr.adopt_object_count(session, worksheet_id, row_id, expected_row_ids=set(body.expected_row_ids),
                                           actor=user.employee_no)
    except WorksheetNotFound:
        raise worksheet_not_found(worksheet_id) from None
    except wr.RowNotFound:
        raise NotFoundError("列不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "row",
                                               "row_id": str(row_id)}) from None
    except (NotEditable, svc.DraftStateConflict) as exc:
        raise ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT}) from None
    return ObjectCountPlanOut(**wr.plan_json(plan))


@router.get("/worksheets/{worksheet_id}/rows/{row_id}/events", response_model=RowEventsOut, dependencies=[Depends(worksheet_access)])
async def list_row_events(
    worksheet_id: uuid.UUID,
    row_id: uuid.UUID,
    access: WorksheetAccess = Depends(worksheet_access),
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> RowEventsOut:
    """一列的處理紀錄（新的在前，最多 200 筆；抽屜的「處理紀錄」分頁）。草稿列只給擁有者與 approver／admin。"""
    try:
        items = await wr.row_events(session, worksheet_id, row_id,
                                    include_drafts=can_see_drafts(user, access.owner_employee_no))
    except wr.RowNotFound:
        raise NotFoundError("列不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "row",
                                               "row_id": str(row_id)}) from None
    return RowEventsOut.model_validate({"row_id": row_id, "items": items})
