"""v2 詞彙庫主數據 API（FE-5）：list / create / patch / soft-delete。

對外取資料的單一入口；現以本地 DB（LocalDbProvider 精神）為後援，日後可換 MasterDataProvider
從外部系統（PLM/MES/ERP）取得。被已發布 WI 引用者只可軟刪（is_active=false），不可硬刪（E1）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.auth.worksheet_access import WorksheetAccess, worksheet_access
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.schemas.v2.vocab import (
    CandidateMergeIn,
    CandidateSimilar,
    CandidateVocabOut,
    VocabItemIn,
    VocabItemOut,
    VocabPatchIn,
    VocabTranslatedOut,
    VocabTranslateIn,
    VocabTranslateOut,
    VocabTranslateSkippedOut,
)
from ddm_v2.services.v2.access_rules import can_see_drafts, worksheet_not_found

router = APIRouter(prefix="/api/v2", tags=["v2-vocab"])


def _vocab_not_found(item_id: uuid.UUID) -> NotFoundError:
    """ADR-034 §D3/A4：詞彙 404 → NotFoundError 統一信封（結構化 detail + 相容鍵）。"""
    msg = f"詞彙不存在：{item_id}"
    return NotFoundError(msg, detail={"code": ErrorCode.NOT_FOUND, "resource": "vocab", "id": str(item_id)})


def _out(v: WorkVocabItem, state: str | None = None) -> VocabItemOut:
    from ddm_v2.services.v2.vocab_candidate_service import zh_is_machine

    return VocabItemOut(id=v.id, kind=v.kind, name_zh=v.name_zh, name_en=v.name_en,
                        external_code=v.external_code, source_system=v.source_system, is_active=v.is_active,
                        status=v.status or "active", candidate_source=v.candidate_source, name_en_state=state,  # type: ignore[arg-type]
                        name_zh_machine=zh_is_machine(v))


async def _out_with_state(session: AsyncSession, v: WorkVocabItem) -> VocabItemOut:
    from ddm_v2.services.v2.vocab_translation_service import states_for

    return _out(v, (await states_for(session, [v])).get(v.id))


@router.get("/vocab", response_model=list[VocabItemOut])
async def list_vocab(
    kind: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    include_inactive: bool = Query(default=False),
    sku_id: uuid.UUID | None = Query(default=None, description="帶入時一併列出這個 SKU 的候選物件（ADR-040 D2）"),
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> list[VocabItemOut]:
    stmt = select(WorkVocabItem).where(WorkVocabItem.deleted_at.is_(None))
    # 正式主數據一律列出；候選只在指定 SKU 時列出該 SKU 的（主數據頁不帶 sku_id，看不到候選）
    scope = WorkVocabItem.status == "active"
    if sku_id is not None:
        scope = scope | ((WorkVocabItem.status == "candidate") & (WorkVocabItem.candidate_sku_id == sku_id))
    stmt = stmt.where(scope)
    if not include_inactive:
        stmt = stmt.where(WorkVocabItem.is_active.is_(True))
    if kind:
        from ddm_v2.services.v2.vocab_kinds import canonical

        stmt = stmt.where(WorkVocabItem.kind == canonical(kind))  # 舊類別名稱仍可查（ADR-043 §5）
    if q:
        # 英文原名移到 name_en 的詞彙也要用英文找得到
        stmt = stmt.where(or_(WorkVocabItem.name_zh.ilike(f"%{q}%"), WorkVocabItem.name_en.ilike(f"%{q}%")))
    stmt = stmt.order_by(WorkVocabItem.kind, WorkVocabItem.name_zh).offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    from ddm_v2.services.v2.vocab_translation_service import states_for

    states = await states_for(session, list(rows))
    return [_out(v, states.get(v.id)) for v in rows]


@router.post("/vocab", response_model=VocabItemOut, status_code=201)
async def create_vocab(payload: VocabItemIn, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(require_role("analyst"))) -> VocabItemOut:
    if payload.candidate_sku_id is not None:
        # ADR-040 D2：工時表裡新增的物件 → 這個 SKU 的候選（同名正式詞彙或候選已存在就直接回它）
        from ddm_v2.models.v2.org import Sku
        from ddm_v2.services.v2.vocab_candidate_service import KINDS, resolve

        if payload.kind not in KINDS:
            raise ValidationError(f"kind {payload.kind} cannot be a candidate",
                                  detail={"code": ErrorCode.VALIDATION_ERROR, "field": "kind"})
        if await session.get(Sku, payload.candidate_sku_id) is None:
            raise NotFoundError("SKU 不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "sku",
                                                     "id": str(payload.candidate_sku_id)})
        from ddm_v2.services.v2 import vocab_kinds as vk

        # 在「到哪裡」等可選地點的格新增「左手」之類：建成手（ADR-043 D1）
        kind = vk.HAND if payload.kind == vk.PLACE and vk.is_hand_name(payload.name_zh) else payload.kind
        hit = await resolve(session, sku_id=payload.candidate_sku_id, kind=kind, text=payload.name_zh,
                            source="manual", name_en=payload.name_en)
        if hit is None:  # 正規化後是空字串（例：只有全形空白）
            raise ValidationError("名稱不能是空白", detail={"code": ErrorCode.VALIDATION_ERROR, "field": "name_zh"})
        return await _out_with_state(session, hit)
    v = WorkVocabItem(id=uuid.uuid4(), kind=payload.kind, name_zh=payload.name_zh, name_en=payload.name_en,
                      external_code=payload.external_code or None, source_system=payload.source_system, site_id=payload.site_id)
    session.add(v)
    await session.flush()
    return await _out_with_state(session, v)


@router.patch("/vocab/{item_id}", response_model=VocabItemOut)
async def patch_vocab(item_id: uuid.UUID, payload: VocabPatchIn, session: AsyncSession = Depends(get_db_session, scope="function"), user: CurrentUser = Depends(require_role("analyst"))) -> VocabItemOut:
    if payload.kind is not None:
        # 改類別可能改指草稿工時表的列（另建新物件，ADR-043）：鎖順序與存檔、核准、合併一致——先工時表、後詞彙
        from ddm_v2.services.v2 import vocab_candidate_service as _cand

        await _cand.lock_worksheets(session, await _cand.draft_worksheets_using(session, item_id))
    # 鎖列：attributes 會被整份寫回，不能蓋掉背景翻譯 worker 同時寫的鍵
    v = (await session.execute(select(WorkVocabItem).where(WorkVocabItem.id == item_id).with_for_update()
                               .execution_options(populate_existing=True))).scalar_one_or_none()
    if v is None or v.deleted_at is not None:
        raise _vocab_not_found(item_id)
    from ddm_v2.services.v2.audit_service import log_audit
    from ddm_v2.services.v2.vocab_candidate_service import ZH_MACHINE_KEY, zh_is_machine
    from ddm_v2.services.v2.vocab_candidate_service import normalize as _norm

    was_machine = zh_is_machine(v)
    zh_changed = payload.name_zh is not None and _norm(payload.name_zh) != _norm(v.name_zh)
    if payload.name_zh is not None and v.status == "candidate":
        # 候選改名：同 SKU 同類不能重名（唯一索引），先查好回 409，不讓 IntegrityError 變 500
        from ddm_v2.services.v2.vocab_candidate_service import clean_name

        name = clean_name(payload.name_zh)
        if await _candidate_name_taken(session, v, name, payload.kind or v.kind):
            raise ConflictError("這個 SKU 已有同名的候選物件",
                                detail={"code": ErrorCode.VOCAB_CANDIDATE_NAME_TAKEN, "id": str(v.id)})
        payload.name_zh = name
    if payload.kind is not None and payload.kind != v.kind:
        v = await _change_kind(session, v, payload.kind, payload.clear_conflicting_zones, user)
    if payload.name_zh is not None:
        v.name_zh = payload.name_zh
    # 人改了中文名，或明確按「確認中文」：不再是「機器翻譯、待覆核」（只改英文名不算看過中文）
    if was_machine and (zh_changed or payload.confirm_name_zh):
        v.attributes = {k: x for k, x in (v.attributes or {}).items() if k != ZH_MACHINE_KEY}
        await log_audit(session, entity_type="vocab_item", entity_id=v.id,
                        action="name_zh_edit" if zh_changed else "name_zh_confirm",
                        from_status=None, to_status=None, actor=user.employee_no, payload={"name_zh": v.name_zh})
    if "name_en" in payload.model_fields_set:
        # 用「有沒有送這個鍵」而不是「值是不是 None」判斷——schema 把空白/空字串的英文名
        # 正規化成 None（清掉英文名是合法操作），若照 `is not None` 判會變成靜默不生效。
        v.name_en = payload.name_en
    if payload.external_code is not None and (payload.external_code or None) != v.external_code:
        code = payload.external_code or None
        if code and (await session.execute(select(WorkVocabItem.id).where(
                WorkVocabItem.external_code == code, WorkVocabItem.id != v.id))).first():
            raise ConflictError("這個外部碼已被別的詞彙使用",
                                detail={"code": ErrorCode.CONFLICT, "field": "external_code", "id": str(v.id)})
        v.external_code = code
    if payload.is_active is not None:
        v.is_active = payload.is_active
    await session.flush()
    return await _out_with_state(session, v)


async def _candidate_name_taken(session: AsyncSession, v: WorkVocabItem, name: str, kind: str) -> bool:
    """候選同名（同 SKU；零件、地點、工具同一組，與比對 `resolve` 一致）。先查好回 409，不讓 IntegrityError 變 500。"""
    from ddm_v2.services.v2 import vocab_kinds as vk
    from ddm_v2.services.v2.vocab_candidate_service import normalize

    group = vk.group_of(kind)
    dup = (await session.execute(
        select(WorkVocabItem.name_zh).where(
            WorkVocabItem.status == "candidate", WorkVocabItem.candidate_sku_id == v.candidate_sku_id,
            WorkVocabItem.kind.in_(group), WorkVocabItem.deleted_at.is_(None), WorkVocabItem.id != v.id)
    )).scalars().all()
    return any(normalize(n) == normalize(name) for n in dup)


async def _change_kind(session: AsyncSession, v: WorkVocabItem, kind: str, clear_zones: bool, user: CurrentUser,
                       ) -> WorkVocabItem:
    """改物件類別（ADR-043 D1）。回傳改完的詞彙（另建新物件時是新的那一筆）。

    - 候選（只屬於一個 SKU）：analyst 可改。正式詞彙（跨 SKU 共用）：approver 以上。
    - **已凍結版本不變**：改到或改離工具會改變 LB 匯出的工具持有判定（看 `kind == 'tool'`）。詞彙被已核准、已退役版本的列用到時，
      另建一個新類別的同名物件給草稿版本用，舊的留給已凍結版本（`split_for_kind`；Howard 2026-12-21 選 B）。
      已凍結版本釘住的設置版本裡的歸區不清（畫面標「需重新歸區」）。
    - 草稿列上用到它的格不能放新類別（例：元件只能是零件）→ 409 `VOCAB_KIND_FIELD_CONFLICT`，列出是哪些格。
    - 歸區與新類別不符（例：零件改成工具，原本歸在拿料區）：沒帶 `clear_conflicting_zones` → 409 列出幾筆、哪些設置版本；
      帶了就清掉那些歸區（只清草稿工時表在用或沒人用的設置版本）。稽核記一筆。
    """
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone, ZoneCategory
    from ddm_v2.services.v2 import vocab_candidate_service as cand
    from ddm_v2.services.v2 import vocab_kinds as vk
    from ddm_v2.services.v2.audit_service import log_audit

    if v.status != "candidate" and not user.has("approver"):
        raise ForbiddenError("正式詞彙的類別只有 approver 以上能改（會影響所有 SKU）",
                             detail={"code": ErrorCode.FORBIDDEN, "id": str(v.id)})
    if v.status == "candidate" and await _candidate_name_taken(session, v, v.name_zh, kind):
        raise ConflictError("這個 SKU 已有同名的候選物件",
                            detail={"code": ErrorCode.VOCAB_CANDIDATE_NAME_TAKEN, "id": str(v.id)})
    used = await cand.field_usage(session, v.id, None if v.status != "candidate" else
                                  await cand.draft_worksheet_ids(session, v.candidate_sku_id))
    if bad := sorted(f for f in used if not vk.allowed(f, kind)):
        raise ConflictError("草稿裡有格位不能放這個類別", detail={
            "code": ErrorCode.VOCAB_KIND_FIELD_CONFLICT, "id": str(v.id), "fields": bad})
    if v.status == "active" and vk.tool_flip(v.kind, kind) and (frozen := await cand.frozen_row_refs(session, v.id)):
        new, stats = await cand.split_for_kind(session, v, kind, actor=user.employee_no)
        await log_audit(session, entity_type="vocab_item", entity_id=v.id, action="kind_split", from_status=None,
                        to_status=None, actor=user.employee_no,
                        payload={"from_kind": v.kind, "to_kind": kind, "new_vocab_id": str(new.id),
                                 "frozen_rows": frozen, **stats})
        return new
    frozen_layouts = set((await session.execute(
        select(MostWorksheet.layout_version_id).join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
        .where(ProcessVersion.status != "draft", MostWorksheet.layout_version_id.is_not(None))
    )).scalars())
    rows = (await session.execute(
        select(SkuObjectZone, ZoneCategory.code).join(SkuZone, SkuZone.id == SkuObjectZone.zone_id)
        .join(ZoneCategory, ZoneCategory.id == SkuZone.category_id).where(SkuObjectZone.vocab_item_id == v.id)
    )).all()
    conflicts = [oz for oz, code in rows if not vk.zone_allowed(kind, code)]
    clearable = [oz for oz in conflicts if oz.layout_version_id not in frozen_layouts]
    if clearable and not clear_zones:  # 只有凍結版本的不符歸區（不會清）時不必問
        raise ConflictError("改類別後有歸區不符，確認後會清掉這些歸區", detail={
            "code": ErrorCode.VOCAB_KIND_ZONES_CONFLICT, "id": str(v.id), "count": len(clearable),
            "kept_frozen": len(conflicts) - len(clearable),
            "layout_version_ids": sorted({str(oz.layout_version_id) for oz in conflicts})})
    for oz in clearable:
        await session.delete(oz)
    before = v.kind
    v.kind = kind
    await log_audit(session, entity_type="vocab_item", entity_id=v.id, action="kind_change", from_status=None,
                    to_status=None, actor=user.employee_no,
                    payload={"from_kind": before, "to_kind": kind, "cleared_zones": len(clearable),
                             "kept_frozen_zones": len(conflicts) - len(clearable)})
    return v


@router.delete("/vocab/{item_id}", status_code=204)
async def soft_delete_vocab(item_id: uuid.UUID, session: AsyncSession = Depends(get_db_session, scope="function"), _: CurrentUser = Depends(require_role("analyst"))) -> None:
    v = await session.get(WorkVocabItem, item_id)
    if v is None or v.deleted_at is not None:
        raise _vocab_not_found(item_id)
    if v.status == "candidate":
        from ddm_v2.models.v2.worksheet import WiRow
        from ddm_v2.services.v2.vocab_candidate_service import ROW_FIELDS

        used = (await session.execute(
            select(WiRow.id).where(or_(*(getattr(WiRow, f) == v.id for f in ROW_FIELDS))).limit(1)
        )).first()
        if used is not None:
            raise ConflictError("這個候選物件還有列在用，不能刪除",
                                detail={"code": ErrorCode.VOCAB_CANDIDATE_IN_USE, "id": str(v.id)})
    v.is_active = False
    v.deleted_at = datetime.now(timezone.utc)
    await session.flush()


# ════════ 候選物件（ADR-040 D2，V2）════════


@router.get("/worksheets/{worksheet_id}/candidate-vocab", response_model=list[CandidateVocabOut], dependencies=[Depends(worksheet_access)])
async def list_candidate_vocab(
    worksheet_id: uuid.UUID,
    access: WorksheetAccess = Depends(worksheet_access),
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> list[CandidateVocabOut]:
    """這份工時表用到的候選物件（工時表列、未寫入草稿分開計數）；列上的會在核准時升格。附名稱相近的正式詞彙。

    analyst 以上：計數含編輯區草稿（ADR-038：編輯區對 viewer 不開放）。
    """
    from ddm_v2.models.v2.worksheet import MostWorksheet
    from ddm_v2.services.v2 import vocab_candidate_service as cand

    if await session.get(MostWorksheet, worksheet_id) is None:
        raise worksheet_not_found(worksheet_id)
    from ddm_v2.services.v2.vocab_candidate_service import zh_is_machine
    from ddm_v2.services.v2.vocab_translation_service import states_for

    listed = await cand.list_for_worksheet(
        session, worksheet_id, include_drafts=can_see_drafts(user, access.owner_employee_no))
    states = await states_for(session, [c for c, _n, _nd in listed])
    out: list[CandidateVocabOut] = []
    for c, n, nd in listed:
        sim = await cand.similar_active(session, c)
        out.append(CandidateVocabOut(
            id=c.id, kind=c.kind, name_zh=c.name_zh, name_en=c.name_en, candidate_source=c.candidate_source,
            name_en_state=states.get(c.id),  # type: ignore[arg-type]
            name_zh_machine=zh_is_machine(c),
            row_count=n, draft_row_count=nd, similar=[CandidateSimilar(id=s.id, name_zh=s.name_zh, name_en=s.name_en) for s in sim],
        ))
    return out


@router.post("/vocab/{item_id}/merge", response_model=VocabItemOut)
async def merge_candidate_vocab(
    item_id: uuid.UUID,
    payload: CandidateMergeIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> VocabItemOut:
    """候選物件併入同類的正式詞彙：這個 SKU 草稿工時表的列、草稿、物件歸區改指過去，候選名稱記成同義詞。
    回傳合併後的正式詞彙；稽核記一筆（誰、從哪個候選、到哪個詞彙、改了幾列）。"""
    from ddm_v2.services.v2 import vocab_candidate_service as cand
    from ddm_v2.services.v2.audit_service import log_audit

    peek = await session.get(WorkVocabItem, item_id)
    if peek is None or peek.deleted_at is not None:
        raise _vocab_not_found(item_id)
    # 鎖順序與核准、存檔一致：先工時表、後詞彙
    await cand.lock_draft_worksheets(session, peek.candidate_sku_id)
    src = (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id == item_id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if src is None or src.deleted_at is not None:
        raise _vocab_not_found(item_id)
    dst = await session.get(WorkVocabItem, payload.into_vocab_id)
    if dst is None or dst.deleted_at is not None:
        raise _vocab_not_found(payload.into_vocab_id)
    from ddm_v2.services.v2 import vocab_kinds as vk

    # 同一個東西：零件與地點之間可以合併（ADR-043 D5）；工具只併工具（工具持有判定看 kind，LB 匯出會變）、手只併手；
    # 而且草稿裡用到候選的每一格都要能放目標的類別（例：元件只能是零件）
    used = await cand.draft_field_usage(session, src.candidate_sku_id, src.id)
    ok_kind = (vk.group_of(src.kind) == vk.group_of(dst.kind) and not vk.tool_flip(src.kind, dst.kind)
               and all(vk.allowed(f, dst.kind) for f in used))
    if src.status != "candidate" or dst.status != "active" or not dst.is_active or not ok_kind:
        raise ValidationError("只能把候選物件合併到相容類別的正式詞彙（零件↔地點；工具只併工具；手只併手）",
                              detail={"code": ErrorCode.VOCAB_MERGE_INVALID, "id": str(item_id),
                                      "into_vocab_id": str(dst.id)})
    stats = await cand.merge_into(session, src, dst)
    await log_audit(session, entity_type="vocab_item", entity_id=src.id, action="merge", from_status="candidate",
                    to_status="merged", actor=user.employee_no,
                    payload={"into_vocab_id": str(dst.id), "name_zh": src.name_zh, **stats})
    return await _out_with_state(session, dst)


# ════════ 英文名稱翻譯（ADR-040 D4，V5）════════


@router.post("/vocab/translate-names", response_model=VocabTranslateOut)
async def translate_vocab_names(
    payload: VocabTranslateIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    user: CurrentUser = Depends(require_role("analyst")),
) -> VocabTranslateOut:
    """把 `name_en` 為空的詞彙，經 ai_service 譯成英文（標「機器翻譯、待覆核」，覆核走英文覆核分頁）。

    一次最多 40 筆；`remaining` > 0 就再呼叫一次。ai_service 不可用、開關關閉或額度用完時 HTTP 仍是 200，
    `ai_error` 帶分類，資料維持「待翻譯」（降級，ADR-037 D2）。不覆蓋已有的英文名。
    """
    from ddm_v2.services.v2.vocab_translation_service import translate_missing_names

    if payload.sku_id is not None:
        from ddm_v2.models.v2.org import Sku

        if await session.get(Sku, payload.sku_id) is None:
            raise NotFoundError("SKU 不存在", detail={"code": ErrorCode.NOT_FOUND, "resource": "sku",
                                                     "id": str(payload.sku_id)})
    res = await translate_missing_names(session, actor=user.employee_no, ids=payload.ids, sku_id=payload.sku_id)
    return VocabTranslateOut(
        translated=[VocabTranslatedOut(id=t.id, name_en=t.name_en, name_zh=t.name_zh) for t in res.translated],
        skipped=[VocabTranslateSkippedOut(id=k.id, reason=k.reason) for k in res.skipped],  # type: ignore[arg-type]
        remaining=res.remaining, ai_error=res.ai_error)
