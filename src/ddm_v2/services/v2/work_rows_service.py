"""步驟 4「草稿與工時表」的統一列表與一次確認（ADR-041 §2.6、§3.2 D2、§3.4）。

- `list_work_rows`：已寫入的工時表列（依 seq）＋未寫入的草稿（接在表尾），一張表回傳；每列帶處理紀錄（`row_stages`）
  與讀取時算的檢查（`row_checks`）。匯出、LB、Level、核准仍只讀 `wi_rows`（ADR-038 I2 不變）。
- `confirm_all`：「確認全部未確認的列」＝確認＋寫入一次做完（ADR-041 §1「只確認一次」）：
  1. 計算過期（`compute_stale`）的待確認草稿先自動重算；
  2. 跑全部檢查，有「擋下」就整筆不做，丟 `RowsBlocked`（列出列與代碼）；
  3. 把待確認的草稿確認，再把所有已確認的草稿寫入工時表（同 `commit_drafts`，含 revision CAS 與過期檢查）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, get_args

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
from ddm_v2.schemas.v2.wi_draft import DismissableHint
from ddm_v2.services.v2 import row_checks as rc
from ddm_v2.services.v2 import row_records as rr
from ddm_v2.services.v2.wi_draft_service import draft_source_texts
from ddm_v2.services.v2.worksheet_service import WorksheetNotFound, read_worksheet

OPEN_STATUSES = ("pending", "confirmed")


class RowNotFound(Exception):
    """列不屬於這份工時表，也沒有紀錄。"""


class NothingToReview(Exception):
    """這一列沒有「不認得的代碼」要核對（409）。"""

    def __init__(self) -> None:
        super().__init__("這一列沒有需要核對的代碼")


class NoSuchHint(ConflictError):
    """這一列沒有這個可略過的數量提示（409，DomainError 家族，由全域處理器轉信封）。"""

    def __init__(self, code: str) -> None:
        super().__init__(f"這一列沒有可略過的提示：{code}", detail={"code": ErrorCode.CONFLICT})


# 「已核對」寫進處理紀錄的欄位名：`row_checks.substantive_edits` 把它算成人看過並處理（與改內容同等）
REVIEWED_AI_UNKNOWN_CODE = "reviewed_ai_unknown_code"


class RowsBlocked(Exception):
    """有「擋下」的檢查，不能確認（409 `ROWS_BLOCKED`）。`rows`：[(row_id, [代碼…])]。"""

    def __init__(self, rows: list[tuple[uuid.UUID, list[str]]]) -> None:
        self.rows = rows
        super().__init__(f"{len(rows)} 列有待處理的問題，不能確認")


async def _ws_pv(session: AsyncSession, worksheet_id: uuid.UUID) -> tuple[MostWorksheet, ProcessVersion]:
    ws = await session.get(MostWorksheet, worksheet_id)
    pv = await session.get(ProcessVersion, ws.process_version_id) if ws else None
    if ws is None or pv is None:
        raise WorksheetNotFound(str(worksheet_id))
    return ws, pv


async def _open_drafts(session: AsyncSession, worksheet_id: uuid.UUID, *, lock: bool = False) -> list[WiDraftRow]:
    stmt = (select(WiDraftRow).where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status.in_(OPEN_STATUSES))
            .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at, WiDraftRow.id))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return list((await session.execute(stmt)).scalars())


def _row_view(r: dict[str, Any]) -> rc.RowView:
    return rc.RowView(id=uuid.UUID(r["wi_row_id"]), kind="row", status="written",
                      content={k: r.get(k) for k in (*rc.LOCATION_FIELDS, "distance_status")},
                      seq_kind=(r.get("cycle") or {}).get("seq_kind"))


def _stages_json(stages: dict[str, Any]) -> dict[str, Any]:
    return {k: {"outcome": s.outcome, "actor": s.actor, "occurred_at": s.occurred_at.isoformat()}
            for k, s in stages.items()}


async def list_work_rows(session: AsyncSession, worksheet_id: uuid.UUID, *, include_drafts: bool = True) -> dict[str, Any]:
    """`include_drafts=False`：只回已寫入的列（草稿是個人暫存，其他人看不到；S1）。"""
    ws, pv = await _ws_pv(session, worksheet_id)
    ctx = await rc.build_context(session, ws, pv)
    read = await read_worksheet(session, worksheet_id)
    drafts = await _open_drafts(session, worksheet_id) if include_drafts else []
    ids = [uuid.UUID(r["wi_row_id"]) for r in read["rows"]] + [d.id for d in drafts]
    stages = await rr.stages_of(session, worksheet_id, ids)
    edited = await rc.substantive_edits(session, worksheet_id, [d.id for d in drafts])
    sources = await draft_source_texts(session, drafts)
    items: list[dict[str, Any]] = []
    by_code: dict[str, int] = {}
    blocked = 0  # 只數草稿：確認時只檢查未寫入的列
    review = 0  # 只有 AI 審核提示（不擋確認）、沒有擋下問題的草稿（ADR-041 追記 2026-12-30）

    def tally(issues: list[rc.Issue], *, draft: bool) -> list[dict[str, Any]]:
        nonlocal blocked, review
        for i in issues:
            by_code[i.code] = by_code.get(i.code, 0) + 1
        if draft:
            if rc.blocking(issues):
                blocked += 1
            elif rc.needs_ai_review(issues):
                review += 1
        return [i.as_json() for i in issues]

    for r in read["rows"]:
        rid = uuid.UUID(r["wi_row_id"])
        cyc = r.get("cycle") or {}
        items.append({
            "id": rid, "kind": "row", "status": "written", "position": r["seq_no"], "hand": r.get("hand"),
            "wi_group": r.get("wi_group"), "narrative": cyc.get("narrative"), "narrative_en": cyc.get("narrative_en"),
            "total_tmu": cyc.get("total_tmu"), "frequency": r.get("frequency"),
            "distance_status": r.get("distance_status"), "source": None,
            "stages": _stages_json(stages.get(rid, {})),
            "stale_reason": None,
            "source_text": r.get("source_text"), "source_group_key": r.get("source_group_key"),
            "source_row_no": r.get("source_row_no"),
            "issues": tally(rc.checks(_row_view(r), ctx), draft=False),
        })
    for n, d in enumerate(drafts, start=1):
        c = d.content or {}
        view = rc.draft_view(d, stages.get(d.id), edited)
        src = sources[d.id]
        items.append({
            "id": d.id, "kind": "draft", "status": d.status, "position": len(read["rows"]) + n, "hand": c.get("hand"),
            "wi_group": c.get("wi_group"), "narrative": c.get("narrative"), "narrative_en": None,
            "total_tmu": None, "frequency": c.get("frequency"),
            "distance_status": c.get("distance_status"), "source": d.source,
            "stages": _stages_json(stages.get(d.id, {})),
            "stale_reason": d.stale_reason,  # 退回待確認的原因（規則版本或 Excel 列變了；ADR-037 D5）
            # v2_0064：寫入後這三欄原樣進 wi_rows；人工新增沒有原話，也不帶分組鍵
            "source_text": src.text, "source_group_key": d.group_key if src.text else None,
            "source_row_no": src.row_no,
            "issues": tally(rc.checks(view, ctx), draft=True),
        })
    return {
        "worksheet_id": worksheet_id, "revision_no": int(ws.revision_no or 1),
        "layout_version_id": ctx.layout_version_id, "items": items,
        "summary": {"total": len(items), "written": len(read["rows"]), "unconfirmed": len(drafts),
                    "pending": sum(1 for d in drafts if d.status == "pending"),
                    "blocked_rows": blocked, "review_rows": review, "by_code": by_code},
    }


async def confirm_all(session: AsyncSession, worksheet_id: uuid.UUID, *, base_revision: int,
                      actor: str) -> tuple[dict[str, Any], list[WiDraftRow]]:
    """確認並寫入全部未寫入的草稿。擋下 → `RowsBlocked`（呼叫端回滾）。其他錯誤同 `commit_drafts`。

    鎖順序與寫入、確認、距離計算相同：先鎖工時表、再鎖草稿。版本衝突與凍結先於檢查判斷（舊畫面送來的請求
    看到的是「版本衝突／已凍結」，不是「有列要處理」）。"""
    from ddm_v2.services.v2 import draft_distance_service as dd
    from ddm_v2.services.v2 import wi_draft_service as wd
    from ddm_v2.services.v2.worksheet_revision import WorksheetRevisionConflict

    ws = (await session.execute(select(MostWorksheet).where(MostWorksheet.id == worksheet_id).with_for_update()
                                .execution_options(populate_existing=True))).scalar_one_or_none()
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    _ws, pv = await _ws_pv(session, worksheet_id)
    await wd.get_editable_worksheet(session, worksheet_id)  # 凍結 → NotEditable
    if int(ws.revision_no or 1) != base_revision:
        raise WorksheetRevisionConflict(worksheet_id=worksheet_id, current_revision=int(ws.revision_no or 1))
    drafts = await _open_drafts(session, worksheet_id, lock=True)
    if not drafts:
        raise wd.NothingToCommit(str(worksheet_id))
    ctx = await rc.build_context(session, ws, pv)
    stages = await rc.stages_by_row(session, worksheet_id, [d.id for d in drafts])
    stale = [d.id for d in drafts if rc.ComputeStale().check(rc.draft_view(d, stages.get(d.id)), ctx) is not None]
    if stale:  # 系統自動重算（同一把工時表鎖下）
        await dd.compute_draft_distances(session, worksheet_id, actor=actor, draft_ids=stale)
        drafts = await _open_drafts(session, worksheet_id, lock=True)
        stages = await rc.stages_by_row(session, worksheet_id, [d.id for d in drafts])
        ctx = await rc.build_context(session, ws, pv)
    edited = await rc.substantive_edits(session, worksheet_id, [d.id for d in drafts])
    blocked = []
    for d in drafts:
        issues = rc.blocking(rc.checks(rc.draft_view(d, stages.get(d.id), edited), ctx))
        if issues:
            blocked.append((d.id, [i.code for i in issues]))
    if blocked:
        raise RowsBlocked(blocked)
    pending = [d.id for d in drafts if d.status == "pending"]
    if pending:
        await wd.confirm_drafts(session, worksheet_id, draft_ids=pending, actor=actor)
    return await wd.commit_drafts(session, worksheet_id, base_revision=base_revision, actor=actor)


async def review_ai_unknown_code(session: AsyncSession, worksheet_id: uuid.UUID, row_id: uuid.UUID, *,
                                 actor: str) -> bool:
    """人看過 AI 解析出的不認得代碼、確認沒問題（不必改內容）：在處理紀錄記一筆人工處理，之後 `ai_unknown_code` 不再擋下。

    回傳 True＝這次新記錄；False＝這一列早已核對或被人改過（冪等，不重複記）。只有草稿、而且真的有這個提示才能核對。
    """
    from ddm_v2.services.v2 import wi_draft_service as wd

    await wd.get_editable_worksheet(session, worksheet_id)  # 找不到 → WorksheetNotFound；凍結 → NotEditable
    d = (await session.execute(select(WiDraftRow).where(WiDraftRow.id == row_id, WiDraftRow.worksheet_id == worksheet_id)
                               .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if d is None:
        raise RowNotFound(f"{worksheet_id}/{row_id}")
    await wd.get_editable_worksheet(session, worksheet_id)  # 拿到列鎖後再看一次：並行核准時前一次檢查可能已過期
    if d.status == "committed":
        raise wd.DraftStateConflict("已寫入工時表的列不能核對")
    if "ai_unknown_code" not in ((d.parse_snapshot or {}).get("issues") or []):
        raise NothingToReview()
    if row_id in await rc.substantive_edits(session, worksheet_id, [row_id]):
        return False
    # 只追加事件：不是「改內容」，所以不蓋掉 row_stages.human_edit（上一次真正修改的人與時間），也不讓這列多一個修改點
    await rr.record(session, row_id=row_id, worksheet_id=worksheet_id, stage="human_edit", outcome="done", actor=actor,
                    changes={REVIEWED_AI_UNKNOWN_CODE: [False, True]}, detail={"fields": [REVIEWED_AI_UNKNOWN_CODE]},
                    touch_stage=False)
    # 人動過這一列：重新解析同一個 Excel 列時不再整列取代（add_parsed_drafts 以 updated_by 判斷）
    d.updated_by = actor
    d.updated_at = datetime.now(timezone.utc)
    return True


DISMISSABLE_HINTS: tuple[str, ...] = get_args(DismissableHint)


async def dismiss_hint(session: AsyncSession, worksheet_id: uuid.UUID, row_id: uuid.UUID, code: str, *,
                       actor: str) -> bool:
    """「略過」數量提示（ADR-049 A4）：把提示代碼記進 `parse_snapshot.dismissed`，之後該列不再顯示這個提示。

    與「已核對」（`review_ai_unknown_code`）的差別：略過**不算**人改過內容——不寫 `changes`，所以不會讓
    `ai_unknown_code` 被放行，也不會讓其他提示（`ai_semantic_mismatch` 等）一併消失。處理紀錄只留一筆 detail。
    略過會算「人動過這一列」（`updated_by`）：同一個 Excel 列重新解析時不再取代這一列。
    回傳 True＝這次新記錄；False＝早已略過（冪等）。只有草稿、且快照真的有這個建議才能略過；沒有該建議 → `NoSuchHint`（409）。
    """
    from ddm_v2.services.v2 import wi_draft_service as wd

    if code not in DISMISSABLE_HINTS:
        raise NoSuchHint(code)
    await wd.get_editable_worksheet(session, worksheet_id)
    d = (await session.execute(select(WiDraftRow).where(WiDraftRow.id == row_id, WiDraftRow.worksheet_id == worksheet_id)
                               .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if d is None:
        raise RowNotFound(f"{worksheet_id}/{row_id}")
    await wd.get_editable_worksheet(session, worksheet_id)
    if d.status == "committed":
        raise wd.DraftStateConflict("已寫入工時表的列不能略過提示")
    snap = dict(d.parse_snapshot or {})
    if not isinstance(snap.get(code), dict):
        raise NoSuchHint(code)
    dismissed = [x for x in (snap.get("dismissed") or []) if isinstance(x, str)]
    if code in dismissed:
        return False
    snap["dismissed"] = [*dismissed, code]
    d.parse_snapshot = snap
    await rr.record(session, row_id=row_id, worksheet_id=worksheet_id, stage="human_edit", outcome="done", actor=actor,
                    detail={"dismissed_hint": code}, touch_stage=False)
    # 人動過這一列：重新解析同一個 Excel 列時不再整列取代（add_parsed_drafts 以 updated_by 判斷）
    d.updated_by = actor
    d.updated_at = datetime.now(timezone.utc)
    return True


async def row_events(session: AsyncSession, worksheet_id: uuid.UUID, row_id: uuid.UUID, *,
                     include_drafts: bool = True) -> list[dict[str, Any]]:
    """一列的處理紀錄（新的在前）。列必須屬於這份工時表（草稿或工時表列），否則回空。"""
    owned = (await session.execute(select(WiRow.id).where(WiRow.id == row_id, WiRow.worksheet_id == worksheet_id))
             ).first()
    if owned is None and not include_drafts:
        raise RowNotFound(f"{worksheet_id}/{row_id}")  # 草稿列對無權者＝不存在（含已確認寫入後留下的紀錄）
    owned = owned or (await session.execute(select(WiDraftRow.id).where(
        WiDraftRow.id == row_id, WiDraftRow.worksheet_id == worksheet_id))).first()
    events = await rr.events_of(session, worksheet_id, row_id)
    if owned is None and not events:
        raise RowNotFound(f"{worksheet_id}/{row_id}")
    return [{"stage": e.stage, "outcome": e.outcome, "actor": e.actor, "occurred_at": e.occurred_at,
             "detail": e.detail, "changes": e.changes} for e in events]
