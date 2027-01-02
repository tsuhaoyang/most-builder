"""工作區編輯區服務（ADR-038 D2／D3，W1）。

編輯區是工時表的草稿層：人工、單句 AI、整份上傳的產出都先進這裡。對外只有一個動作「確認全部未確認的列」
（`work_rows_service.confirm_all`，ADR-041 §1）：它在同一交易內先 `confirm_drafts`、再 `commit_drafts`，把列一次**追加到工時表最後面**。
因此 `confirmed` 只是交易內的中間狀態；舊資料裡留有 `confirmed` 的列，下次「確認全部」會一併寫入。

寫入走既有的存檔元件，沒有第二套計算或寫入：
- 版本鎖：`bump_worksheet_revision`（CAS，ADR-027 §2）；不符 → 409，整筆回滾，草稿維持待確認。
- TMU：`compute_rows_for_save`（與整份存檔、LB 預覽同一套），以**目標工時表的規則版本**重算，不沿用任何預覽值
  （ADR-037 D3：預覽不是可接受的依據；ADR-038 D3：寫入前重算）。
- 落盤：`persist_computed_rows`＋`finalize_content_change`（與整份存檔共用；content hash、level 驗證、outbox）。
- level 欄位留空，由人事後標註（ADR-037 D5）；不支援插入中間，一律追加到表尾（Howard 2026-11-23）。

只在**草稿版本**的工序上可以新增、修改、確認並寫入；讀取不限。
"""
from __future__ import annotations

import logging
import math
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.import_staging import ImportRow
from ddm_v2.models.v2.rule_set import RuleSet
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult
from ddm_v2.nlp.hands import Hand, hands_of_rows, mentions_hand
from ddm_v2.nlp.quantities import names_a_tool, restore_tool_name
from ddm_v2.schemas.v2.most import CycleIn
from ddm_v2.schemas.v2.wi_draft import WiDraftContent, WiDraftCreateItem
from ddm_v2.schemas.v2.worksheet import LevelFieldsIn, WiRowSaveIn, WorksheetSaveIn
from ddm_v2.services.v2 import object_count_plan as ocp
from ddm_v2.services.v2 import row_records as rr
from ddm_v2.services.v2 import vocab_kinds as vk
from ddm_v2.services.v2.no_distance import ZERO_SLOTS, m_verbs, put_back, zero_distances
from ddm_v2.services.v2.no_distance_history import KEY, MARKED, still_cleared
from ddm_v2.services.v2.row_checks import NO_DISTANCE
from ddm_v2.services.v2.rule_set_service import get_active_rule_set_code
from ddm_v2.services.v2.worksheet_revision import bump_worksheet_revision, canonical_json, sha256_hex

if TYPE_CHECKING:
    from ddm_v2.auth.deps import CurrentUser
    from ddm_v2.nlp.quantities import CountHint
from ddm_v2.services.v2.worksheet_service import (
    NotEditable,
    RowOrigin,
    RowSequenceError,
    RuleSetNotFound,
    WorksheetNotFound,
    assert_version_still_draft,
    compute_rows_for_save,
    finalize_content_change,
    persist_computed_rows,
)

logger = logging.getLogger(__name__)

# 一份工時表的編輯區最多幾列（含已寫入的紀錄）。整份上傳上限 1000 列 Excel、一句通常拆 2–3 個 motion，
# 5000 留了餘裕；「確認全部」一次處理所有未寫入的列，所以總數上限也是單次寫入的上限（擋住用大量草稿讓寫入超時）。
MAX_DRAFTS_PER_WORKSHEET = 5000

# 草稿來源 → 寫入工時表後的 `wi_rows.provenance`。rule_based（含 AI 降級）是 MOST 自己的解析、經人確認，
# 和人工建的列同等看待；只有外部 AI 的產出標 ai_external（ADR-037 D5）。
_PROVENANCE_BY_SOURCE = {
    "manual": "manual",
    "rule_based": "manual",
    "ai_service": "ai_external",
    "imported": "imported",
}


class DraftNotFound(Exception):
    pass


class DraftStateConflict(Exception):
    """草稿的狀態不允許這個動作（例：修改或刪除已寫入的草稿）。"""


class NothingToCommit(Exception):
    pass


class TooManyDrafts(Exception):
    pass


class DraftIncomplete(Exception):
    """解析出的草稿不完整（或引擎算不過）且沒有人補過 cycle，不能寫入（ADR-037 D3）。對使用者，「確認全部」先以 `ROWS_BLOCKED`（`parse_incomplete`）擋下；這裡是寫入當下的第二道防線。"""

    def __init__(self, draft_ids: Sequence[uuid.UUID]) -> None:
        self.draft_ids = sorted(draft_ids, key=str)
        super().__init__(f"有 {len(self.draft_ids)} 列草稿解析不完整，請先補齊")


class DraftsStale(Exception):
    """留在 `confirmed` 的舊草稿過期（ADR-037 D5）：draft_id → 原因。新流程的草稿確認與寫入同一交易，確認時已重設基準，不會走到這裡。"""

    def __init__(self, reasons: dict[uuid.UUID, str]) -> None:
        self.reasons = reasons
        super().__init__(f"{len(reasons)} 列草稿已過期")


class DraftContentInvalid(Exception):
    """存著的草稿內容驗證不過（例：之後 schema 加嚴）。帶 draft_id 讓使用者知道是哪一列。"""

    def __init__(self, draft_id: uuid.UUID, message: str) -> None:
        super().__init__(message)
        self.draft_id = draft_id


class DraftComputeError(Exception):
    """寫入時引擎算不出某一列。帶 draft_id（不是寫入時才產生的 wi_row id），使用者才找得到是哪一列。"""

    def __init__(self, draft_id: uuid.UUID, exc: Exception) -> None:
        super().__init__(str(exc))
        self.draft_id = draft_id
        self.cause = exc


def _provenance_for(d: WiDraftRow) -> str:
    """寫入後的 `wi_rows.provenance`：外部 AI 一律 ai_external；其餘來自 Excel 列的標 imported（沿用匯入的語意）。"""
    if d.source == "ai_service":
        return "ai_external"
    if d.import_row_id is not None:
        return "imported"
    return _PROVENANCE_BY_SOURCE[d.source]


MAX_SOURCE_TEXT = 2000


def import_row_text(row: ImportRow) -> str | None:
    """Excel 列的原話：正規化後的 description；沒有就找原始資料的 description。空白視為沒有。"""
    for src in (row.normalized_data, row.raw_data):
        v = (src or {}).get("description")
        if v is not None and str(v).strip():
            return str(v).strip()[:MAX_SOURCE_TEXT]
    return None


@dataclass(frozen=True)
class DraftSourceText:
    """一列草稿的原話。`text`：建草稿（解析）當下存在 parse_snapshot 的輸入句，沒有才用 Excel 列的 description；人工新增為空。"""

    text: str | None = None
    row_no: int | None = None


async def load_import_rows(session: AsyncSession, drafts: Sequence[WiDraftRow]) -> dict[uuid.UUID, ImportRow]:
    """草稿用到的匯入列（一次查完）。"""
    ids = {d.import_row_id for d in drafts if d.import_row_id is not None}
    if not ids:
        return {}
    return {r.id: r for r in (await session.execute(select(ImportRow).where(ImportRow.id.in_(ids)))).scalars()}


async def draft_source_texts(
    session: AsyncSession, drafts: Sequence[WiDraftRow], import_rows: dict[uuid.UUID, ImportRow] | None = None
) -> dict[uuid.UUID, DraftSourceText]:
    """草稿 id → 原話。原話以解析當下存在 parse_snapshot.source_text 的句子為準（匯入列事後被改也不變）；
    沒有 snapshot 句子才讀匯入列的 description。列號只有匯入列有（匯入列已刪＝SET NULL，列號為空）。"""
    rows = import_rows if import_rows is not None else await load_import_rows(session, drafts)
    out: dict[uuid.UUID, DraftSourceText] = {}
    for d in drafts:
        row = rows.get(d.import_row_id) if d.import_row_id is not None else None
        snap_text = ((d.parse_snapshot or {}).get("source_text") or "").strip()[:MAX_SOURCE_TEXT] or None
        text = snap_text or (import_row_text(row) if row is not None else None)
        out[d.id] = DraftSourceText(text=text, row_no=row.source_row_no if row is not None else None)
    return out


def cycle_hash(cycle: dict[str, Any]) -> str:
    """草稿 cycle 的雜湊（不含 rule_set_code：寫入時一律換成工時表的版本）。判斷人有沒有補過解析結果。"""
    return sha256_hex(canonical_json({k: v for k, v in (cycle or {}).items() if k != "rule_set_code"}))


DISTANCE_SLOTS = ("a0", "a3", "m3", "a6", "b1", "b4")


def slot_values(cycle: dict[str, Any]) -> dict[str, Any]:
    """距離與 B 格位的比對值（ADR-040 V3：判斷格位「解析後／上次計算後有沒有被人改過」）。
    A：[reach_cm, foot_cm]；m3：各分量的 distance_cm；b1／b4：b_code（沒有＝None）。"""
    out: dict[str, Any] = {}
    for slot in DISTANCE_SLOTS:
        v = (cycle or {}).get(slot) or {}
        if slot == "m3":
            out[slot] = [float(c.get("distance_cm") or 0) for c in (v.get("m_components") or [])]
        elif slot in ("b1", "b4"):
            out[slot] = v.get("b_code") or None
        else:
            out[slot] = [float(v.get("reach_cm") or 0), float(v.get("foot_cm") or 0)]
    return out


def is_unfilled_incomplete(d: WiDraftRow) -> bool:
    """解析時不完整、而且 cycle 到現在還沒被人改過。人工草稿（沒有 parse_snapshot）一律 False。"""
    snap = d.parse_snapshot
    if not snap or snap.get("complete"):
        return False
    return cycle_hash((d.content or {}).get("cycle") or {}) == snap.get("cycle_hash")


async def _current_import_hashes(
    session: AsyncSession, row_ids: Sequence[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    ids = [r for r in row_ids if r is not None]
    if not ids:
        return {}
    rows = (await session.execute(select(ImportRow.id, ImportRow.input_hash).where(ImportRow.id.in_(ids)))).all()
    return {r.id: r.input_hash for r in rows}


async def detect_stale(
    session: AsyncSession, ws: MostWorksheet, drafts: Sequence[WiDraftRow]
) -> dict[uuid.UUID, str]:
    """ADR-037 D5 的過期條件中，草稿層要判斷的兩個（版本非草稿、工時表被刪、revision 鎖另外處理）：
    - 工時表改綁規則版本（`default_rule_set_id` 與草稿的基準不同）；
    - 來源 Excel 列的輸入變了或被刪了（輸入雜湊不同）。
    一般存檔（revision 遞增）不算過期：草稿追加到表尾，不引用既有列。
    """
    hashes = await _current_import_hashes(session, [d.import_row_id for d in drafts])
    out: dict[uuid.UUID, str] = {}
    for d in drafts:
        if d.source_rule_set_id != ws.default_rule_set_id:
            out[d.id] = "rule_set_changed"
            continue
        want = (d.parse_snapshot or {}).get("import_input_hash")
        if want is not None and (d.import_row_id is None or hashes.get(d.import_row_id) != want):
            out[d.id] = "import_row_changed"
    return out


async def mark_stale_drafts(session: AsyncSession, worksheet_id: uuid.UUID, *, actor: str) -> dict[uuid.UUID, str]:
    """把已確認但過期的草稿退回待確認並記原因（寫入失敗後另開交易呼叫）。鎖順序同 commit：先工時表、再草稿。"""
    await session.execute(select(MostWorksheet.id).where(MostWorksheet.id == worksheet_id).with_for_update())
    ws = await _get_worksheet(session, worksheet_id)
    await session.refresh(ws)
    drafts = list(
        (
            await session.execute(
                select(WiDraftRow)
                .where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status == "confirmed")
                .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at, WiDraftRow.id)
                .with_for_update()
            )
        ).scalars()
    )
    stale = await detect_stale(session, ws, drafts)
    now = _now()
    for d in drafts:
        if d.id in stale:
            d.status = "pending"
            d.stale_reason = stale[d.id]
            d.confirmed_by = None
            d.confirmed_at = None
            d.updated_by = actor
            d.updated_at = now
    await session.flush()
    return stale


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _get_worksheet(session: AsyncSession, worksheet_id: uuid.UUID) -> MostWorksheet:
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    return ws


async def _require_editable(session: AsyncSession, ws: MostWorksheet) -> None:
    pv = await session.get(ProcessVersion, ws.process_version_id)
    if pv is not None and pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可編輯（請另存新檔）")


async def assert_room_for(session: AsyncSession, worksheet_id: uuid.UUID, n: int = 1) -> None:
    """編輯區還放得下 n 列（先擋，免得 AI 回來才發現滿了、額度白花）。寫入時 add_drafts 會在鎖內再檢查一次。"""
    existing = (
        await session.execute(select(func.count()).select_from(WiDraftRow).where(WiDraftRow.worksheet_id == worksheet_id))
    ).scalar_one()
    if existing + n > MAX_DRAFTS_PER_WORKSHEET:
        raise TooManyDrafts(f"編輯區最多 {MAX_DRAFTS_PER_WORKSHEET} 列（目前 {existing}）")


async def get_editable_worksheet(session: AsyncSession, worksheet_id: uuid.UUID) -> MostWorksheet:
    """取工時表並確認它的工序版本仍是草稿（先擋，免得為一份不能寫的工時表花 AI 額度）。"""
    ws = await _get_worksheet(session, worksheet_id)
    await _require_editable(session, ws)
    return ws


async def _get_draft(session: AsyncSession, draft_id: uuid.UUID, *, for_update: bool = False) -> WiDraftRow:
    stmt = select(WiDraftRow).where(WiDraftRow.id == draft_id)
    if for_update:
        stmt = stmt.with_for_update()
    draft = (await session.execute(stmt)).scalar_one_or_none()
    if draft is None:
        raise DraftNotFound(str(draft_id))
    return draft


async def list_drafts(session: AsyncSession, worksheet_id: uuid.UUID) -> list[WiDraftRow]:
    await _get_worksheet(session, worksheet_id)
    return list(
        (
            await session.execute(
                select(WiDraftRow)
                .where(WiDraftRow.worksheet_id == worksheet_id)
                .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at)
            )
        ).scalars()
    )


async def add_drafts(
    session: AsyncSession,
    worksheet_id: uuid.UUID,
    items: Sequence[WiDraftCreateItem],
    *,
    source: str,
    actor: str,
    ai_parse_run_id: uuid.UUID | None = None,
    import_row_ids: Sequence[uuid.UUID | None] | None = None,
    ai_candidates: Sequence[dict[str, Any] | None] | None = None,
    parse_snapshots: Sequence[dict[str, Any] | None] | None = None,
) -> list[WiDraftRow]:
    """新增草稿列。手動路由只傳 `source='manual'`；解析產生的草稿走 `add_parsed_drafts`。"""
    if source not in _PROVENANCE_BY_SOURCE:
        raise ValueError(f"unknown draft source: {source}")
    if parse_snapshots is not None and len(parse_snapshots) != len(items):
        raise ValueError("parse_snapshots must align with items")
    if import_row_ids is not None and len(import_row_ids) != len(items):
        raise ValueError("import_row_ids must align with items")
    if ai_candidates is not None and len(ai_candidates) != len(items):
        raise ValueError("ai_candidates must align with items")
    ws = await _get_worksheet(session, worksheet_id)
    await _require_editable(session, ws)
    # 鎖住工時表列：同一份工時表的並行新增依序配 sort_order，總數上限也不會被並行繞過
    await session.execute(select(MostWorksheet.id).where(MostWorksheet.id == worksheet_id).with_for_update())
    existing = (
        await session.execute(select(func.count()).select_from(WiDraftRow).where(WiDraftRow.worksheet_id == worksheet_id))
    ).scalar_one()
    if existing + len(items) > MAX_DRAFTS_PER_WORKSHEET:
        raise TooManyDrafts(f"編輯區最多 {MAX_DRAFTS_PER_WORKSHEET} 列（目前 {existing}，本次 {len(items)}）")

    next_sort = (
        await session.execute(
            select(func.coalesce(func.max(WiDraftRow.sort_order), 0)).where(WiDraftRow.worksheet_id == worksheet_id)
        )
    ).scalar_one()
    now = _now()
    out: list[WiDraftRow] = []
    for i, item in enumerate(items):
        next_sort += 1
        content = item.content.model_dump(mode="json")
        if content["distance_status"] == NO_DISTANCE:
            content["cycle"] = zero_distances(content["cycle"])
        draft = WiDraftRow(
            id=uuid.uuid4(),
            worksheet_id=worksheet_id,
            group_key=item.group_key or str(uuid.uuid4()),
            order_in_group=item.order_in_group,
            sort_order=next_sort,
            source=source,
            status="pending",
            content=content,
            ai_candidates=ai_candidates[i] if ai_candidates is not None else None,
            ai_parse_run_id=ai_parse_run_id,
            import_row_id=import_row_ids[i] if import_row_ids is not None else None,
            source_revision=int(ws.revision_no or 1),
            source_rule_set_id=ws.default_rule_set_id,
            parse_snapshot=parse_snapshots[i] if parse_snapshots is not None else None,
            created_by=actor,
            created_at=now,
            updated_at=now,
        )
        session.add(draft)
        out.append(draft)
    await session.flush()
    for d, item in zip(out, items, strict=True):
        await _record_created(session, d, actor=actor)
        if d.content["distance_status"] == NO_DISTANCE:
            typed = slot_values(item.content.model_dump(mode="json")["cycle"])
            d.parse_snapshot = {**(d.parse_snapshot or {}), "no_distance": cleared_mark({}, typed, slot_values(d.content["cycle"]))}
    return out


# 解析結果 → parse 階段：外部 AI 或規則解析完成＝done；試了外部但降級＝degraded；Excel 列沒有可解析內容（空白草稿）＝failed
_PARSE_OUTCOME = {"ai_service": "done", "rule_based": "done", "degraded": "degraded", "none": "failed"}


async def _record_created(session: AsyncSession, d: WiDraftRow, *, actor: str) -> None:
    """ADR-041 §3：新草稿的處理紀錄——輸入；解析過的另記解析與連詞彙。"""
    origin = "upload" if d.import_row_id is not None else ("manual" if d.source == "manual" else "sentence")
    await rr.record(session, row_id=d.id, worksheet_id=d.worksheet_id, stage="input", outcome="done", actor=actor,
                    ref_id=d.import_row_id, detail={"source": origin})
    snap = d.parse_snapshot
    if not snap:
        await rr.record(session, row_id=d.id, worksheet_id=d.worksheet_id, stage="parse", outcome="skipped",
                        actor=rr.SYSTEM, detail={"reason": "manual"})
        return
    planner = snap.get("ai_status")
    if planner not in _PARSE_OUTCOME:
        raise ValueError(f"unknown ai_status in parse snapshot: {planner!r}")
    await rr.record(session, row_id=d.id, worksheet_id=d.worksheet_id, stage="parse",
                    outcome=_PARSE_OUTCOME[planner], actor=rr.SYSTEM, ref_id=d.ai_parse_run_id,
                    detail={"planner": planner, "complete": bool(snap.get("complete")),
                            # 只存 issue 代碼（冒號前），不帶語句原文
                            "issues": [str(i).split(":", 1)[0][:60] for i in (snap.get("issues") or [])[:10]]})
    objs = snap.get("objects") or {}
    if objs:
        await rr.record(session, row_id=d.id, worksheet_id=d.worksheet_id, stage="link", outcome="done",
                        actor=rr.SYSTEM, detail={"linked": len(objs),
                                                 "candidates": sum(1 for o in objs.values() if o.get("candidate"))})


async def patch_draft(
    session: AsyncSession, draft_id: uuid.UUID, content: WiDraftContent, *, actor: str, distances_seen: bool = False,
) -> WiDraftRow:
    """`distances_seen`：在畫面上標了「無距離」、還沒存就改標「手動」——目前的 A、M 距離（0）是人看著認可的。"""
    draft = await _get_draft(session, draft_id, for_update=True)
    if draft.status == "committed":
        raise DraftStateConflict("已寫入工時表的草稿不能修改")
    ws = await _get_worksheet(session, draft.worksheet_id)
    await _require_editable(session, ws)
    await _write_content(session, draft, content.model_dump(mode="json"), actor=actor, distances_seen=distances_seen)
    await session.flush()
    return draft


async def set_frequency(session: AsyncSession, draft: WiDraftRow, n: int, *, actor: str,
                        adopted_from: uuid.UUID | None = None) -> None:
    """只改「這一句做幾次」（呼叫端已鎖列並檢查可編輯）。`adopted_from`：按「採用」的那一列（自己，或同一句的另一列）——
    採用只同意次數，沒有核對這一列的格位，所以不算「人處理過」（`row_checks.substantive_edits`），不會順便放行 `ai_unknown_code`。"""
    detail = {"adopted_from": str(adopted_from)} if adopted_from is not None else {}
    await _write_content(session, draft, {**(draft.content or {}), "frequency": float(n)}, actor=actor, detail=detail)


async def _write_content(session: AsyncSession, draft: WiDraftRow, content: dict[str, Any], *, actor: str,
                         detail: dict[str, Any] | None = None, distances_seen: bool = False) -> None:
    """改草稿內容：記處理紀錄、退回待確認、記誰改的。「此動作無距離」的規則（2027-01-02 裁決）：

    - 標著：A、M 的距離一律是 0，清掉的值記在 `parse_snapshot.no_distance.was`；
    - 改成「手動」（或別的狀態）：目前的 A、M 距離算人認可的（`kept`），系統不再重填；
    - 取消（狀態清空）：人填過的距離還原，其餘由系統重算。
    """
    before = dict(draft.content or {})
    was_status, status = before.get("distance_status"), content.get("distance_status")
    snap = dict(draft.parse_snapshot or {})
    mark = dict(snap.get("no_distance") or {})
    target, old = content, slot_values(before.get("cycle") or {})
    # 換了 M 的動作：舊動作的移動距離不適用，不放回去
    other_m = m_verbs((before.get("cycle") or {}).get("m3")) != m_verbs((content.get("cycle") or {}).get("m3"))
    # 取消標記、還沒重算就改標「手動」：畫面上的 0 一樣是人看著標的
    undone = was_status is None and mark.get("recompute") is True
    accepts = status not in (None, NO_DISTANCE) and (was_status == NO_DISTANCE or distances_seen or undone)
    if status == NO_DISTANCE or (accepts and distances_seen):
        # 送來的 0 可能只是畫面上已經清掉的：先放回原值，剩下的差別才是人改的
        sent = slot_values(content.get("cycle") or {})
        content = {**content, "cycle": put_back(content.get("cycle") or {}, {s: old[s] for s in ZERO_SLOTS if not any(sent[s]) and not (s == "m3" and other_m)})}
    # 人這次改過的格位：標記以前記的原值不再適用（之後取消標記不可還原成更早的值）
    given = slot_values(content.get("cycle") or {})
    changed = {s for s in ZERO_SLOTS if given[s] != old[s]}
    if (changed or other_m) and mark:
        mark = {**mark, "slots": [s for s in mark.get("slots") or [] if s not in changed],
                "was": {s: v for s, v in (mark.get("was") or {}).items() if s not in changed and not (s == "m3" and other_m)}}
    if status == NO_DISTANCE or (accepts and distances_seen):
        target = {**content, "cycle": zero_distances(content["cycle"])} if status == NO_DISTANCE else target
        mark = cleared_mark(mark, slot_values(content["cycle"]), slot_values(target["cycle"]))
    if accepts:
        mark = {**mark, "kept": {s: v for s, v in slot_values(target.get("cycle") or {}).items() if s in ZERO_SLOTS and v}}
    elif status is None and was_status is not None and mark:
        typed = await _typed_distances(session, draft, mark.get("was") or {})
        now = slot_values(content.get("cycle") or {})
        target = {**content, "cycle": put_back(content.get("cycle") or {}, {s: v for s, v in typed.items() if not any(now[s])})}
        mark = {"slots": [s for s in mark.get("slots") or [] if s not in typed], "recompute": True}
    if mark:
        if is_unfilled_incomplete(draft) and not rr.diff(_content_view({"cycle": before.get("cycle")}), _content_view({"cycle": content.get("cycle")})):
            snap["cycle_hash"] = cycle_hash(target["cycle"])  # 只清了距離，不算「人補過」：解析不完整的把關不變
        draft.parse_snapshot = {**snap, "no_distance": mark}
    draft.content = target
    # 標記帶來的距離變動不是人核對過格位：和人改的其他內容分開記（`row_checks.substantive_edits`、`slots_edited` 都不算它）
    by_person = rr.diff(_content_view(before), _content_view(content))
    by_mark = rr.diff(_content_view(content), _content_view(target))
    if by_mark and "distance_status" in by_person:
        by_mark["distance_status"] = by_person.pop("distance_status")
    for part, extra in ((by_person, detail or {}), (by_mark, {"no_distance": True})):
        if part:
            await rr.record(session, row_id=draft.id, worksheet_id=draft.worksheet_id, stage="human_edit", outcome="done",
                            actor=actor, changes=part, detail={"fields": sorted(part), **extra})
    # 改了內容就要重新確認
    draft.status = "pending"
    draft.confirmed_by = None
    draft.confirmed_at = None
    draft.updated_by = actor
    draft.updated_at = _now()


def cleared_mark(mark: dict[str, Any], old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """`parse_snapshot.no_distance`：`slots`＝標「無距離」清成 0 的格位（取消後由系統重算，不當成人填的 0），`was`＝清掉的值（給人看、取消時還原）。"""
    gone = {s: old[s] for s in ZERO_SLOTS if any(old[s]) and not any(new[s])}
    slots = {*(mark.get("slots") or []), *gone}
    return {"slots": [s for s in ZERO_SLOTS if s in slots], "was": {**(mark.get("was") or {}), **gone}, "recompute": True}


async def _typed_distances(session: AsyncSession, draft: WiDraftRow, was: dict[str, Any]) -> dict[str, Any]:
    """標「無距離」之前的距離裡，人填的那幾格。沒有解析值的列（手動新增）：不是上次系統填的就是人填的。"""
    from ddm_v2.services.v2.draft_distance_service import slots_edited

    if not was:
        return {}
    snap = draft.parse_snapshot or {}
    applied = (snap.get("distance") or {}).get("applied") or {}
    edited = {s for _id, s in await slots_edited(session, draft.worksheet_id, [draft.id])}
    return {s: v for s, v in was.items() if s in edited or ("parsed_slots" not in snap and applied.get(s) != v)}


def _content_view(content: dict[str, Any]) -> dict[str, Any]:
    """比對用的草稿內容：cycle 攤平成格位一層（changes 才看得出改了哪一格），其餘欄位照原樣。"""
    out = {k: v for k, v in (content or {}).items() if k != "cycle"}
    for k, v in ((content or {}).get("cycle") or {}).items():
        out[f"cycle.{k}"] = v
    return out


async def delete_draft(session: AsyncSession, draft_id: uuid.UUID, *, actor: str) -> None:
    """刪除尚未寫入的草稿。pending／confirmed 的草稿還沒進工時表，所以不寫稽核表，只留伺服器 log（誰刪了誰建的哪一列）。"""
    draft = await _get_draft(session, draft_id, for_update=True)
    if draft.status == "committed":
        raise DraftStateConflict("已寫入工時表的草稿是紀錄，不能刪除")
    ws = await _get_worksheet(session, draft.worksheet_id)
    await _require_editable(session, ws)
    logger.info(
        "worksheet draft deleted: draft=%s worksheet=%s status=%s created_by=%s deleted_by=%s",
        draft.id, draft.worksheet_id, draft.status, draft.created_by, actor,
    )
    await rr.record_deleted(session, row_ids=[draft.id], worksheet_id=draft.worksheet_id, actor=actor,
                            detail={"where": "draft"})
    await session.delete(draft)
    await session.flush()


async def confirm_drafts(
    session: AsyncSession,
    worksheet_id: uuid.UUID,
    *,
    draft_ids: Sequence[uuid.UUID],
    actor: str,
) -> list[WiDraftRow]:
    """確認指定的草稿（只由 `work_rows_service.confirm_all` 呼叫，與寫入同一交易）。已確認的列維持不變；已寫入的列不能再確認。"""
    ws = await _get_worksheet(session, worksheet_id)
    await _require_editable(session, ws)
    # 鎖定順序與 commit_drafts 相同，避免兩邊交錯取鎖而死鎖
    stmt = (
        select(WiDraftRow)
        .where(WiDraftRow.worksheet_id == worksheet_id)
        .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at, WiDraftRow.id)
        .where(WiDraftRow.id.in_(list(draft_ids)))
        .with_for_update()
    )
    drafts = list((await session.execute(stmt)).scalars())
    missing = set(draft_ids) - {d.id for d in drafts}
    if missing:
        raise DraftNotFound(", ".join(sorted(str(m) for m in missing)))
    committed = [d for d in drafts if d.status == "committed"]
    if committed:
        raise DraftStateConflict(f"已寫入工時表的草稿不能再確認：{sorted(str(d.id) for d in committed)}")
    pending = [d for d in drafts if d.status == "pending"]
    incomplete = [d.id for d in pending if is_unfilled_incomplete(d)]
    if incomplete:
        raise DraftIncomplete(incomplete)
    # 確認＝人看過目前的內容：以現在的規則版本與 Excel 列為新的基準，清掉過期標記
    hashes = await _current_import_hashes(session, [d.import_row_id for d in pending])
    now = _now()
    for d in pending:
        d.status = "confirmed"
        d.confirmed_by = actor
        d.confirmed_at = now
        d.updated_by = actor
        d.updated_at = now
        d.stale_reason = None
        d.source_rule_set_id = ws.default_rule_set_id
        if d.parse_snapshot and d.parse_snapshot.get("import_input_hash") is not None:
            d.parse_snapshot = {**d.parse_snapshot, "import_input_hash": hashes.get(d.import_row_id)}
    await session.flush()
    return drafts


async def _target_rule_set_code(session: AsyncSession, ws: MostWorksheet) -> str:
    """寫入用目標工時表的規則版本（ADR-037 D3：目標 worksheet 的 rule-set，不是「當前 active」）。"""
    if ws.default_rule_set_id is not None:
        rs = await session.get(RuleSet, ws.default_rule_set_id)
        if rs is None:
            raise RuleSetNotFound(str(ws.default_rule_set_id))
        return rs.code
    return await get_active_rule_set_code(session)


target_rule_set_code = _target_rule_set_code


async def commit_drafts(
    session: AsyncSession,
    worksheet_id: uuid.UUID,
    *,
    base_revision: int,
    actor: str,
) -> tuple[dict[str, Any], list[WiDraftRow]]:
    """把所有已確認的草稿追加到工時表最後面（ADR-038 D3「寫入工時表」）。回傳 (工時表讀取結果, 寫入的草稿)。

    同一交易內：CAS revision → 以目標規則版本重算 → 寫 wi_row／cycle／level → 草稿標 committed 並記寫入的列 id。
    任何一步失敗都整個回滾（呼叫端的 session）。
    """
    ws = await _get_worksheet(session, worksheet_id)
    await _require_editable(session, ws)
    # 先 CAS 版本鎖、再取草稿：兩個同時按「寫入」的請求，第二個會拿到 409（版本衝突）而不是「沒有可寫入的列」。
    # 失敗（含後面的 NothingToCommit）由呼叫端整筆回滾，版本號不會白白增加。
    await bump_worksheet_revision(
        session, worksheet_id=worksheet_id, base_revision=base_revision, edited_by=actor
    )
    # 拿到列鎖後再確認版本仍是 draft（並行核准時，進入時的檢查可能已過期）
    await assert_version_still_draft(session, ws.process_version_id)
    drafts = list(
        (
            await session.execute(
                select(WiDraftRow)
                .where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status == "confirmed")
                .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at, WiDraftRow.id)
                .with_for_update()
            )
        ).scalars()
    )
    if not drafts:
        raise NothingToCommit(str(worksheet_id))
    # ADR-037 D3「可接受的 motion」：解析出的草稿要完整、引擎算得過（下面 compute_rows_for_save 會再算一次，
    # 算不過就整筆失敗）；不完整的只有在人補過 cycle 之後才可接受。確認時已擋過，這裡是寫入當下的權威檢查。
    incomplete = [d.id for d in drafts if is_unfilled_incomplete(d)]
    if incomplete:
        raise DraftIncomplete(incomplete)
    stale = await detect_stale(session, ws, drafts)
    if stale:
        # 呼叫端回滾本交易後，以 `mark_stale_drafts` 另開交易把它們退回待確認
        raise DraftsStale(stale)

    code = await _target_rule_set_code(session, ws)
    next_seq = (
        await session.execute(
            select(func.coalesce(func.max(WiRow.seq_no), 0)).where(WiRow.worksheet_id == worksheet_id)
        )
    ).scalar_one()

    # 匯入列的出處：import_row → excel_imports.id
    import_ids: dict[uuid.UUID, uuid.UUID] = {}
    row_ids = [d.import_row_id for d in drafts if d.import_row_id is not None]
    import_rows = await load_import_rows(session, drafts)
    sources = await draft_source_texts(session, drafts, import_rows)  # v2_0064：原話隨列寫入
    for rid in row_ids:
        if rid in import_rows:
            import_ids[rid] = import_rows[rid].import_id

    new_rows: list[WiRowSaveIn] = []
    origin_by_row: dict[uuid.UUID, RowOrigin] = {}
    draft_by_row: dict[uuid.UUID, uuid.UUID] = {}
    for i, d in enumerate(drafts, start=1):
        try:
            content = WiDraftContent.model_validate(d.content)
        except PydanticValidationError as exc:
            raise DraftContentInvalid(d.id, f"草稿內容不合格：{exc.error_count()} 個錯誤") from exc
        cycle = content.cycle.model_copy(update={"rule_set_code": code})
        if content.distance_status == NO_DISTANCE and (old := cycle.model_dump(mode="json")) != (new := zero_distances(old)):
            # 2027-01-02 裁決之前標的草稿：寫入時補清，留紀錄
            cycle = CycleIn.model_validate(new)
            d.content = {**d.content, "cycle": new}
            snap = dict(d.parse_snapshot or {})
            d.parse_snapshot = {**snap, "no_distance": cleared_mark(snap.get("no_distance") or {}, slot_values(old), slot_values(new))}
            await rr.record(session, row_id=d.id, worksheet_id=worksheet_id, stage="compute", outcome="done", actor=rr.SYSTEM,
                            changes=rr.diff(_content_view({"cycle": old}), _content_view({"cycle": new})),
                            detail={"by": actor, "no_distance": True}, touch_stage=False)
        # ADR-041 §3.2 D1：一列一生一個 id——寫入後的工時表列沿用草稿 id
        row_id = d.id
        new_rows.append(
            WiRowSaveIn(
                id=row_id,
                seq_no=next_seq + i,
                sub_activity=content.sub_activity,
                key_parts=content.key_parts,
                hand=content.hand,
                object_vocab_id=content.object_vocab_id,
                from_vocab_id=content.from_vocab_id,
                to_vocab_id=content.to_vocab_id,
                tool_vocab_id=content.tool_vocab_id,
                component_vocab_id=content.component_vocab_id,
                frequency=content.frequency,
                narrative=content.narrative,
                wi_group=content.wi_group,
                distance_status=content.distance_status,
                cycle=cycle,
                level=LevelFieldsIn(),
            )
        )
        origin_by_row[row_id] = RowOrigin(
            provenance=_provenance_for(d),
            source_import_id=import_ids.get(d.import_row_id) if d.import_row_id else None,
            source_text=sources[d.id].text,
            # 人工新增沒有原話，也就不成「一句」：不帶分組鍵（同組的人工列不會被歸成一句）
            source_group_key=d.group_key if sources[d.id].text else None,
            source_row_no=sources[d.id].row_no,
        )
        draft_by_row[row_id] = d.id
        d.committed_wi_row_id = row_id

    try:
        computed, ctx = await compute_rows_for_save(session, ws, WorksheetSaveIn(rows=new_rows))
    except RowSequenceError as exc:
        raise DraftComputeError(draft_by_row.get(exc.row_id, exc.row_id), exc) from exc
    persist_computed_rows(
        session,
        worksheet_id=worksheet_id,
        computed=computed,
        rs_row=ctx.rs_row,
        origin_of=lambda r: origin_by_row[r.id],
    )
    # ADR-038 D6：經新工作區寫入過的工時表開啟距離完成檢查，之後不自動關閉
    ws.distance_check_required = True
    now = _now()
    for d in drafts:
        d.status = "committed"
        d.committed_by = actor
        d.committed_at = now
        d.updated_by = actor
        d.updated_at = now
        # 草稿標「無距離」清掉的距離：跟著寫進工時表的那一筆紀錄
        was = ((d.parse_snapshot or {}).get("no_distance") or {}).get("was") or {} if d.content["distance_status"] in MARKED else {}
        left = still_cleared(was, d.content["cycle"])
        await rr.record(session, row_id=d.id, worksheet_id=worksheet_id, stage="confirm", outcome="done", actor=actor,
                        detail={"confirmed_by": d.confirmed_by, **({KEY: left} if left else {})})
    await session.flush()
    out = await finalize_content_change(session, ws, edited_by=actor)
    return out, drafts


# ════════ 解析結果 → 編輯區（ADR-038 D2 情境 2／3，W3）════════

# 解析不出 cycle 時的佔位（讓這一列照樣進編輯區給人補）。parse_snapshot.complete=False 且 cycle 沒被改過 → 不能確認。
PLACEHOLDER_CYCLE: dict[str, Any] = {"seq": "GM"}
WI_GROUP_MAX = 200
MAX_SNAPSHOT_ISSUES = 50
MAX_ISSUE_CHARS = 200
# 每個參數只留前幾個候選；整列候選序列化後超過上限就不存（只影響「哪些格是 AI 填的」的顯示，不進計算）
MAX_TOP_K = 5
MAX_CANDIDATES_BYTES = 16 * 1024


@dataclass(frozen=True)
class ParsedDraft:
    item: WiDraftCreateItem
    candidates: dict[str, Any] | None
    snapshot: dict[str, Any]


def _engine_ok(d: CycleDraft) -> bool:
    return d.engine_result is not None and not any(i.startswith("engine_reject_") for i in d.issues)


def drafts_from_parse(
    result: ParseRunResult,
    *,
    text: str,
    hand: str | None,
    wi_group: str | None,
    ai_status: str,
    group_key: str | None = None,
) -> list[ParsedDraft]:
    """把一次解析（一句 WI）轉成同一組的草稿列，依 action 順序。純函式。

    - 每個 motion 一列；同一句共用 `group_key`；`wi_group` 預設原句，超過 200 字截斷並記在 snapshot（ADR-037 D5）。
    - cycle 用解析的預覽值（AI 路徑是候選算的預覽，`chosen` 仍空；ADR-038 D3：畫面上預填、狀態 pending）。
    - `complete`＝解析判定完整且引擎算得過（engine_gate 無 `engine_reject_*`）＝ADR-037 D3「可接受的 motion」。
    - 一個 motion 都沒解析出來時，仍放一列佔位（降級或失敗的結果照樣進編輯區，ADR-038 D3）。
    - 手別：`hand`（Excel 欄或使用者主動選的）→ 句子明寫的（`nlp.hands`）→ 留空；不採信 ai_service 的提示（ADR-037 D3）。
      `snapshot.hand`＝{source: given｜sentence｜null, said: 句子對這一列寫的手別, unclear: 句子寫到手但對不出這一列}。
    """
    key = group_key or str(uuid.uuid4())
    raw_group = (wi_group or text or "").strip()
    truncated = len(raw_group) > WI_GROUP_MAX
    group = raw_group[:WI_GROUP_MAX] or None
    order = {a.action_id: a.sequence_order for a in result.plan.actions}
    cands_by_action: dict[str, list[dict[str, Any]]] = {}
    for c in result.slot_candidates:
        dumped_c = c.model_dump(mode="json")
        dumped_c["top_k"] = (dumped_c.get("top_k") or [])[:MAX_TOP_K]
        cands_by_action.setdefault(c.action_id, []).append(dumped_c)
    drafts = sorted(result.drafts, key=lambda d: (order.get(d.action_id, 10**9), d.action_id))
    out: list[ParsedDraft] = []
    if not drafts:
        drafts = [CycleDraft(action_id="none", cycle=None, complete=False, issues=["no_motion_parsed"])]
    # ai_service 回了不在允許清單的代碼（mapper 已丟掉、不進計算）：ai_service 端的 schema 驗證不完整
    # （2026-11-24 ai_service 查明，修正為 S-085／poc004），在那之前每一列都要讓審核的人看得到（放最前面，不被截斷）。
    unknown_code = "ai_unknown_code" in result.routing_reasons
    # ADR-049 D6：逐 motion 的「需要審核」旗標（語意不符、疑似重複）；只標記，不影響 cycle 與 complete
    flags_by_action = {
        lb.get("action_id"): [f for f in (lb.get("review_flags") or []) if isinstance(f, str)]
        for lb in ((result.provenance or {}).get("motion_labels") or []) if isinstance(lb, dict)
    }
    actions, labels = {a.action_id: a for a in result.plan.actions}, _motion_labels(result)
    said = hands_of_rows(text, [_object_text(a, labels) if (a := actions.get(d.action_id)) is not None else None for d in drafts])
    hands_unclear = mentions_hand(text)
    given = cast("Hand | None", hand)
    for idx, d in enumerate(drafts):
        hand = given or said[idx]
        issues = list(d.issues)
        if unknown_code and "ai_unknown_code" not in issues:
            issues.insert(0, "ai_unknown_code")
        issues.extend(f for f in flags_by_action.get(d.action_id, ()) if f not in issues)
        complete = bool(d.complete and d.cycle and _engine_ok(d))
        narrative = (d.narrative or None) and d.narrative[:2000]
        try:
            content = WiDraftContent(hand=hand, narrative=narrative, wi_group=group, cycle=d.cycle or PLACEHOLDER_CYCLE)
        except PydanticValidationError:
            content = WiDraftContent(hand=hand, narrative=narrative, wi_group=group, cycle=PLACEHOLDER_CYCLE)
            complete = False
            issues.append("cycle_invalid")
        dumped = content.model_dump(mode="json")
        snapshot = {
            "complete": complete,
            "issues": [i[:MAX_ISSUE_CHARS] for i in issues[:MAX_SNAPSHOT_ISSUES]],
            "cycle_hash": cycle_hash(dumped["cycle"]),
            # ADR-040 V3：解析當下的距離與 B 格位值；計算子步驟據此判斷「沒人改過」才覆蓋（AI 的估計值不採用）
            "parsed_slots": slot_values(dumped["cycle"]),
            "ai_status": ai_status,
            "action_id": d.action_id,
            "routing_status": result.routing_status,
            "wi_group_truncated": truncated,
            "hand": {"source": "given" if given else "sentence" if hand else None, "said": said[idx],
                     "unclear": hands_unclear and said[idx] is None},
        }
        cands = cands_by_action.get(d.action_id)
        if cands and len(canonical_json(cands)) > MAX_CANDIDATES_BYTES:
            cands = None
            snapshot["candidates_dropped"] = True
        out.append(
            ParsedDraft(
                item=WiDraftCreateItem(content=content, group_key=key, order_in_group=idx),
                candidates={"slot_candidates": cands} if cands else None,
                snapshot=snapshot,
            )
        )
    return out


def parsed_source(ai_status: str) -> str:
    """草稿來源：外部 AI 成功＝ai_service；沒試或降級＝rule_based（ADR-038 D2）。"""
    return "ai_service" if ai_status == "ai_service" else "rule_based"


async def add_parsed_drafts(
    session: AsyncSession,
    worksheet_id: uuid.UUID,
    result: ParseRunResult,
    *,
    text: str,
    hand: str | None,
    wi_group: str | None,
    ai_status: str,
    actor: str,
    import_row: ImportRow | None = None,
    excel_quantity: Any = None,
) -> list[WiDraftRow]:
    """解析結果寫進編輯區。來自 Excel 列時（`import_row`）同一列重新解析會取代它沒人動過的草稿；
    已經有人確認、寫入或修改過的不再追加（人已經處理了），回傳空 list。
    """
    # 先鎖工時表（與 add_drafts 同一把鎖）：同一 Excel 列的兩個解析不會都判定「沒人動過」而各寫一份
    await session.execute(select(MostWorksheet.id).where(MostWorksheet.id == worksheet_id).with_for_update())
    if import_row is not None:
        existing = list(
            (
                await session.execute(
                    select(WiDraftRow).where(
                        WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.import_row_id == import_row.id
                    )
                )
            ).scalars()
        )
        # 有人確認、寫入或改過（updated_by 有值）就不動它們，也不追加重複的列
        if any(d.status != "pending" or d.updated_by is not None for d in existing):
            return []
        if existing:
                    await rr.record_deleted(session, row_ids=[d.id for d in existing], worksheet_id=worksheet_id, actor=actor,
                                    detail={"where": "draft", "reason": "reparsed"})
        for d in existing:
            await session.delete(d)
        await session.flush()
    result, fragments = repair_names(result, text)
    parsed = drafts_from_parse(result, text=text, hand=hand, wi_group=wi_group, ai_status=ai_status)
    parsed = [ParsedDraft(p.item, p.candidates, {**p.snapshot, "name_fragment": f}) if (f := fragments.get(p.snapshot["action_id"])) else p
              for p in parsed]
    parsed = await link_parsed_objects(session, worksheet_id, parsed, result, ai_status=ai_status)
    parsed = apply_quantity_suggestions(parsed, result)  # ADR-049 A3：只記建議，不改任何值
    if import_row is not None:
        parsed = apply_excel_quantity(parsed, result, excel_quantity, vocab_tools=await _vocab_tools(session, parsed))
    # v2_0064：記下原話（單句輸入沒有匯入列，只能存在這裡；Excel 列以匯入列的 description 為準）
    src_text = ((import_row_text(import_row) if import_row is not None else None) or (text or "").strip())[:MAX_SOURCE_TEXT]
    snapshots = [
        {**p.snapshot, "source_text": src_text or None,
         **({"import_input_hash": import_row.input_hash} if import_row is not None else {})}
        for p in parsed
    ]
    created = await add_drafts(
        session,
        worksheet_id,
        [p.item for p in parsed],
        source=parsed_source(ai_status),
        actor=actor,
        ai_parse_run_id=uuid.UUID(result.run_id) if result.run_id else None,
        import_row_ids=[import_row.id] * len(parsed) if import_row is not None else None,
        ai_candidates=[p.candidates for p in parsed],
        parse_snapshots=snapshots,
    )
    if import_row is not None:
        await resequence_open_drafts(session, worksheet_id, import_id=import_row.import_id)
    return created


async def resequence_open_drafts(session: AsyncSession, worksheet_id: uuid.UUID, *, import_id: uuid.UUID) -> None:
    """這一份 Excel 來的草稿依上傳檔列號排（source_row_no → order_in_group），手動新增的排在最後。

    解析逐列完成、完成順序不等於檔案順序（多 worker、重試），`add_drafts` 又以「目前最大值＋1」配 sort_order，
    所以畫面上會亂序。只看這一份匯入的草稿與手動新增的（別份匯入的不動），在它們「已有的 sort_order 值」內互換
    （不產生新值，不碰已寫入的草稿）；順序已正確就不寫。不動 updated_by（那是「人改過」的訊號）。呼叫端已鎖住工時表。

    為什麼放在每列寫完之後而不是整個 job 收尾：草稿在 job 進行中就會顯示給人看，收尾才排會有一段時間亂序，
    而且 `add_parsed_drafts` 也被直接呼叫（重新解析單列），沒有「收尾」可掛。
    """
    rows = (await session.execute(
        select(WiDraftRow, ImportRow.source_row_no, ImportRow.import_id)
        .outerjoin(ImportRow, ImportRow.id == WiDraftRow.import_row_id)
        .where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status.in_(("pending", "confirmed")))
        .where(or_(WiDraftRow.import_row_id.is_(None), ImportRow.import_id == import_id))
    )).all()
    if len(rows) < 2:
        return

    def key(r: Any) -> tuple[Any, ...]:
        d, row_no, _ = r
        if row_no is not None:
            return (0, row_no, d.order_in_group, d.created_at, str(d.id))
        return (1, d.sort_order, d.created_at, str(d.id))  # 手動新增的：維持彼此順序，排在檔案之後

    current = sorted(rows, key=lambda r: (r[0].sort_order, str(r[0].id)))
    ordered = sorted(rows, key=key)
    if [r[0].id for r in ordered] == [r[0].id for r in current]:
        return  # 順序已正確：不寫
    slots = [r[0].sort_order for r in current]
    for r, so in zip(ordered, slots):
        if r[0].sort_order != so:
            r[0].sort_order = so
    await session.flush()


# ════════ Excel 數量權威（ADR-037 D6，W3b）════════
# Excel 的數量欄是權威；MOST 依序判斷歸屬並**預填**到草稿的 frequency（仍逐項審核，不自動落盤）。
# 每列草稿的 parse_snapshot["quantity"] 記下：Excel 值、套用的規則、這一列有沒有套用、原因（畫面顯示依據，IE 可改）。
#   規則 1：句中有數量詞且數字與 Excel 一致 → 套到物件對得上被修飾物件的 motion，其餘為 1。
#   規則 2：句中沒有數量詞 → 整句重複：套到拆出動作的 motion（ADR-049 A2，不再限 process／move_place）；
#           沒有對應拆解動作的列不套，標「未套用」。拿工具的列與鎖附列也不套、維持 1 次（Howard 2027-01-01 裁決 Q3），
#           鎖附改成建議「鎖附那一格重複 N 次」。句子寫鎖附、AI 卻沒選「鎖附」的那一列同樣不套，提醒先選「鎖附」。分不出是不是工具的列照舊套用。
#   規則 3：AI 已把數量展開成同物件的 N 個 motion → 不套，標審核「AI 已展開成 N 個 motion」。
#   規則 4：其他（對不到、多個候選、數字不一致、Excel 值不是正整數）→ 不猜，標審核。
# 持工具時 QuantityPolicyV2 會改走 repeat_count；外部 AI 的 plan 沒有工具依賴，這裡一律預填 frequency。
# A2 只寫 frequency（這一句做幾次），不寫 repeat_count；持工具的 repeat_count 由 IE 在編輯時自行決定。

# 數量詞之後幾個字內出現物件名稱，視為修飾該物件（例「兩顆螺絲」）；遇到標點就停（不跨子句）
_QTY_OBJECT_WINDOW = 4
_CLAUSE_BREAK = re.compile(r"[，,。．；;、\n]")
# 「次」與「x N」是重複次數，不修飾物件：不靠它綁物件（走規則 4，交 IE）
_REPEAT_UNITS = frozenset({"次", "count"})
# 與 WiDraftContent.frequency 的上限一致
MAX_EXCEL_QUANTITY = 10_000
# 句中「數字＋量詞」的寬鬆偵測：extract_item_counts 的量詞清單外（或寫法特殊）的數量，比不了就交 IE
_LOOSE_COUNT = re.compile(
    r"(?:\d+|[一二兩三四五六七八九十百]+)\s*(?:支|片|根|組|條|顆|件|個|次|台|只|枚|張|塊|套|粒|盒|包|對|雙|排|串|捆|卷|疊"
    r"|pcs?|PCS?|pieces?)"
)


def _excel_quantity(raw: Any) -> tuple[int | None, bool]:
    """回傳 (N, 有效)。沒填或 1 → (None, True)：不處理。非正整數 → (None, False)：規則 4。"""
    if raw is None or raw == "":
        return None, True
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None, False
    if not math.isfinite(v) or v <= 0 or v != int(v) or v > MAX_EXCEL_QUANTITY:
        return None, False
    n = int(v)
    return (None, True) if n == 1 else (n, True)


def _object_text(action: Any, labels: dict[str, Any]) -> str | None:
    role = (getattr(action, "roles", None) or {}).get("object")
    text = getattr(role, "text", None) if role is not None else None
    if not text:
        label = labels.get(action.action_id) or {}
        text = label.get("object_text")
    text = (text or "").strip()
    return text or None


def repair_names(result: ParseRunResult, text: str) -> tuple[ParseRunResult, dict[str, dict[str, str]]]:
    """AI 把工具詞切壞的名稱（`motion_labels`）：補得回的補回，補不回的拿掉、不建候選物件。
    在建草稿時做（不在解析時），所以重用舊解析結果也適用。回（結果, {action_id: {格: 拿掉的文字}}）。純函式。"""
    labels, dropped = [], {}
    raw = (result.provenance or {}).get("motion_labels")
    for lb in raw if isinstance(raw, list) else []:
        if isinstance(lb, dict):
            fixed, bad = {}, {}
            for _field, _role, key in _LINK_FIELDS:
                if isinstance(name := lb.get(key), str) and name.strip():
                    new, broken = restore_tool_name(name, text)
                    fixed[key] = new or ""
                    if broken:
                        bad[key.removesuffix("_text")] = name.strip()[:200]
            lb = {**lb, **fixed}
            if bad:
                dropped[str(lb.get("action_id"))] = bad
        labels.append(lb)
    if not labels:
        return result, {}
    return result.model_copy(update={"provenance": {**result.provenance, "motion_labels": labels}}), dropped


_REPEAT_SLOT = "x4"
_REPEAT_X_CODE = ocp.SCREW_FIX_X_CODE  # X 格，固定秒數 0.216，repeat 整格乘


def _screw_fix_rows(parsed: list[ParsedDraft]) -> list[int]:
    """cycle 的 X 格選了「鎖附」的草稿列索引。"""
    out = []
    for i, p in enumerate(parsed):
        cyc = p.item.content.cycle
        x4 = getattr(cyc, "x4", None)
        if getattr(cyc, "seq", None) == "CM" and x4 is not None and x4.x_code == _REPEAT_X_CODE:
            out.append(i)
    return out


def _unchosen_fix_rows(parsed: list[ParsedDraft], norm: str, objects: Sequence[str | None]) -> frozenset[int]:
    """句子寫鎖附、AI 卻沒選「鎖附」的那一列（最多一列；`object_count_plan.unchosen_fix`）。"""
    found = ocp.unchosen_fix([p.item.content.cycle.model_dump(mode="json") for p in parsed], ocp.Wording(norm), ocp.names_of(objects))
    return frozenset() if found is None else frozenset({found})


def _has_tool_action(result: ParseRunResult) -> bool:
    """拆解結果裡有動作帶「工具」角色（句子沒寫工具詞時的依據）。"""
    for a in result.plan.actions:
        role = (getattr(a, "roles", None) or {}).get("tool")
        if role is not None and getattr(role, "text", None):
            return True
    return False


def _motion_labels(result: ParseRunResult) -> dict[Any, dict[str, Any]]:
    return {lb.get("action_id"): lb for lb in ((result.provenance or {}).get("motion_labels") or []) if isinstance(lb, dict)}


def _repeat_screws(parsed: list[ParsedDraft], result: ParseRunResult) -> CountHint | None:
    """「用工具鎖 N 顆」而且剛好拆出一個鎖附動作。"""
    from ddm_v2.nlp.quantities import detect_repeat_screws

    if len(_screw_fix_rows(parsed)) != 1:
        return None
    return detect_repeat_screws(result.plan.normalized_text or result.plan.source_text or "", tool_in_plan=_has_tool_action(result))


def _locks_again(result: ParseRunResult) -> bool:
    """句子又再鎖一次（「鎖附 12 顆螺絲，鎖緊螺絲」）：一列要重複幾次不確定，不建議數字。"""
    labels = _motion_labels(result)
    names = ocp.names_of(_object_text(a, labels) for a in result.plan.actions)
    return ocp.Wording(result.plan.normalized_text or result.plan.source_text or "").locks_again(names)


def apply_quantity_suggestions(parsed: list[ParsedDraft], result: ParseRunResult) -> list[ParsedDraft]:
    """ADR-049 A3：辨識句中的數量句型，只把建議記在 `parse_snapshot`，**不改 cycle、不改 frequency**。純函式。

    - `repeat_suggestion = {n, slot, evidence, tool}`：「用工具鎖 N 顆」且句子有工具詞、拆解結果剛好有一個動作選了
      「鎖附」（X 格 `x_screw_fix`）→ 建議把那一格重複 N 次。slot 選 X：規則集裡「鎖附」只存在於 X 格
      （M 的 `m_screw` 是「滑出螺絲」，不是鎖附）。有 0 個或多個鎖附動作（含 AI 展開成多個）、
      或句子又再鎖一次，就不確定，不給建議。
    """
    rep = _repeat_screws(parsed, result)
    if rep is None or _locks_again(result):
        return parsed
    (fix,) = _screw_fix_rows(parsed)
    suggestion = {"n": rep.n, "slot": _REPEAT_SLOT, "evidence": rep.evidence, "tool": rep.tool}
    return [
        ParsedDraft(item=p.item, candidates=p.candidates, snapshot={**p.snapshot, **({"repeat_suggestion": suggestion} if i == fix else {})})
        for i, p in enumerate(parsed)
    ]


async def _vocab_tools(session: AsyncSession, parsed: list[ParsedDraft]) -> dict[uuid.UUID, bool]:
    """目標物連到的詞彙是不是工具。正式詞彙以類別為準；候選詞彙的類別只是預設（零件），標成工具才算數，否則看名稱。"""
    from ddm_v2.models.v2.vocab import WorkVocabItem

    ids = {v for p in parsed if (v := p.item.content.object_vocab_id) is not None}
    items = (await session.execute(select(WorkVocabItem).where(WorkVocabItem.id.in_(ids)))).scalars() if ids else ()
    return {v.id: v.kind == vk.TOOL or (v.status == "candidate" and any(names_a_tool(x) for x in (v.name_zh, v.name_en) if x)) for v in items}


def _handles_tool(p: ParsedDraft, action: Any, text: str | None, vocab_tools: Mapping[uuid.UUID, bool]) -> bool:
    """這一列是拿、放下或放回工具：目標物是工具（拿著，P＝保持住，也算；`_vocab_tools`，沒連到詞彙就看名稱的結尾）。
    和 `object_count_plan` 的 `is_tool_name`（名稱裡有工具詞就算）刻意不同：那裡寧可不給採用，這裡寧可照舊帶入。
    對工具做別的動作（推、轉…）不算；把零件放到工具上不算；分不出是不是工具也不算。"""
    p5 = getattr(p.item.content.cycle, "p5", None)
    if action.action_type not in ("acquire", "move_place", "release_return") and getattr(p5, "p_base_code", None) != "p_hold":
        return False
    known = vocab_tools.get(p.item.content.object_vocab_id) if p.item.content.object_vocab_id is not None else None
    return known if known is not None else text is not None and names_a_tool(text)


_RETURNS = re.compile(r"[放歸收送][回還]|歸位|\breturn|\bput(?:s|ting)?\b.{0,30}?\bback\b", re.IGNORECASE)


def apply_excel_quantity(parsed: list[ParsedDraft], result: ParseRunResult, raw_quantity: Any, *,
                         vocab_tools: Mapping[uuid.UUID, bool] = MappingProxyType({})) -> list[ParsedDraft]:
    """依 ADR-037 D6 預填數量並在 snapshot 記依據。不改 cycle，只改 content.frequency。純函式。"""
    from ddm_v2.nlp.quantities import MAX_HINT_COUNT, extract_item_counts, lock_counts, object_counts, tool_word

    n, valid = _excel_quantity(raw_quantity)
    excel_is_one = valid and n is None and raw_quantity not in (None, "")
    if n is None and valid and not excel_is_one:
        return parsed  # Excel 沒填：不處理
    norm = result.plan.normalized_text or ""
    counts = extract_item_counts(norm)  # BL-ENG-29：量詞、兩位數中文數字、英文件數都認得
    actions = {a.action_id: a for a in result.plan.actions}
    labels = _motion_labels(result)
    rows = [(p, actions.get(p.snapshot.get("action_id") or "")) for p in parsed]

    def note(rule: str, applied: set[int], reason: str | None, n_value: Any = n,
             withheld: AbstractSet[int] = frozenset(), tools: AbstractSet[int] = frozenset(),
             unchosen: AbstractSet[int] = frozenset(), unsure: AbstractSet[int] = frozenset()) -> list[ParsedDraft]:
        out = []
        for i, (p, _a) in enumerate(rows):
            q = {"excel": raw_quantity if n_value is None else n_value, "rule": rule, "applied": i in applied,
                 "reason": None if i in applied else ocp.SCREW_FIX_REPEAT if i in withheld
                 else ocp.SCREW_FIX_UNCHOSEN if i in unchosen else ocp.TOOL_ROW if i in tools else ocp.TOOL_ROWS_UNSURE if i in unsure else reason}
            content = p.item.content
            if i in applied:
                content = content.model_copy(update={"frequency": float(n)})
            snap = {**p.snapshot, "quantity": q}
            out.append(ParsedDraft(item=p.item.model_copy(update={"content": content}), candidates=p.candidates,
                                   snapshot=snap))
        return out

    def suggest_repeat(out: list[ParsedDraft], withheld: AbstractSet[int], evidence: str) -> list[ParsedDraft]:
        """沒有預填的鎖附列：只有一列、寫得清楚時建議「鎖附那一格重複 N 次」。`evidence`：句中的數量片段；數量只在 Excel 時是空的。"""
        if len(withheld) == 1 and n is not None and n <= MAX_HINT_COUNT and not ocp.by_hand(norm) and not _locks_again(result) \
                and not any("repeat_suggestion" in p.snapshot for p in out):
            (i,) = withheld
            out[i].snapshot["repeat_suggestion"] = {"n": n, "slot": _REPEAT_SLOT, "evidence": evidence, "tool": tool_word(norm)}
        return out

    if not valid:
        return note("4", set(), "excel_quantity_invalid", n_value=raw_quantity)
    # ADR-049 A3：句子寫「一次拿 N 個」（建議這一句做 N 次，要 IE 確認）或「用工具鎖 N 顆」（建議同一次拿住重複，要 IE 確認）時，
    # Excel 數量不預填成 frequency，留空交 IE。兩者都只在 Excel 數量等於句中 N 時才走這條（不一致仍由規則 4 處理）。
    if n is not None:
        if any(h.n == n for h in object_counts(norm)):
            return note("5", set(), "object_count_not_frequency")
        if (rep := _repeat_screws(parsed, result)) is not None and rep.n == n:
            return note("5", set(), "repeat_suggested")
    if excel_is_one:
        # Excel 寫 1，句子卻寫了別的數量：數字不一致，交 IE（規則 4）；一致或沒寫就不處理
        if any(c.value != 1 for c in counts) or (not counts and _LOOSE_COUNT.search(norm)):
            return note("4", set(), "sentence_quantity_differs", n_value=1)
        return parsed
    if not rows or all(a is None for _p, a in rows):
        return note("4", set(), "no_motion")

    objects = [_object_text(a, labels) if a is not None else None for _p, a in rows]
    unchosen = _unchosen_fix_rows(parsed, norm, objects)
    handles_tool = frozenset(i for i, (p, a) in enumerate(rows) if a is not None and _handles_tool(p, a, objects[i], vocab_tools))
    # 規則 3：同一物件、同一種動作的 motion 剛好 N 個 → AI 已展開（「拿螺絲＋鎖螺絲」不算：動作不同）。
    # 排在規則 1 之前：展開成 N 個 motion 後若再各乘 N，合計會是 N² 倍
    # 拿、放工具的列不算：「拿起子…放回起子」數量 2 不是展開
    # （句子數的就是工具時，在規則 1 找到目標後再看）
    types = [a.action_type if a is not None and i not in handles_tool else None for i, (_p, a) in enumerate(rows)]
    for key in {(o, t) for o, t in zip(objects, types) if o and t}:
        if sum(1 for o, t in zip(objects, types) if (o, t) == key) == n:
            return note("3", set(), "ai_expanded")
    # 沒有物件文字的列：同類型 motion 剛好 N 個也視為展開（否則 N 個再各乘 N 會變 N²）
    for t in {t for o, t in zip(objects, types) if t and not o}:
        if sum(1 for o2, t2 in zip(objects, types) if t2 == t and not o2) == n:
            return note("3", set(), "ai_expanded")

    if counts:
        hits = [c for c in counts if c.value == n]
        if not hits:
            return note("4", set(), "sentence_quantity_differs")
        if any(c.unit in _REPEAT_UNITS for c in hits):
            return note("4", set(), "quantity_target_unclear")
        targets: list[str] = []
        longest = max((len(o) for o in objects if o), default=0)
        for c in hits:
            tail = norm[c.end: c.end + _QTY_OBJECT_WINDOW + longest]
            cut = _CLAUSE_BREAK.search(tail)
            if cut:
                tail = tail[: cut.start()]
            for o in {o for o in objects if o}:
                at = tail.find(o)
                if 0 <= at <= _QTY_OBJECT_WINDOW:
                    targets.append(o)
        if len(set(targets)) != 1:
            return note("4", set(), "quantity_target_unclear")
        target = targets[0]
        # 規則 3，數的就是工具（「拿 2 支起子放到治具」）：同一種動作剛好 N 列（拿、放各 N 列時 2N）＝已展開，不乘。
        # 句子寫了放回、或數量寫了兩次：N 列也可能是拿、放各一列，分不出來 → 一樣不乘，但請人確認
        mine = {i for i, o in enumerate(objects) if o == target}
        same = set(Counter(a.action_type for i, (_p, a) in enumerate(rows) if i in mine and a is not None).values())
        if n is not None and mine <= handles_tool and same & {n, 2 * n}:
            unsure = frozenset(mine) if len(mine) != 2 * n and (_RETURNS.search(norm) or len(targets) > 1) else frozenset()
            return note("3", set(), "ai_expanded", unsure=unsure)
        applied = {i for i, o in enumerate(objects) if o == target}
        # 鎖附：N 只乘鎖附那一格，不預填成整句次數（ADR-049、D3-024）；改成建議，等 IE 確認
        withheld = applied & frozenset(_screw_fix_rows(parsed))
        return suggest_repeat(note("1", applied - withheld - unchosen, "not_the_counted_object", withheld=withheld,
                                   unchosen=applied & unchosen), withheld, hits[0].text)
    if _LOOSE_COUNT.search(norm):
        # 句中有「數字＋量詞」但不是 extract_item_counts 認得的寫法：比不了，不猜
        return note("4", set(), "quantity_target_unclear")
    if locked := lock_counts(norm):
        # 「鎖附螺絲*8」：上面的抽取不認得，但句子有寫數量，不是規則 2
        return note("4", set(), "quantity_target_unclear" if any(h.n == n for h in locked) else "sentence_quantity_differs")

    # 規則 2：沒有數量詞＝整句重複
    # ADR-049 A2：所有動作類型都預填「這一句做幾次」（frequency），不寫 repeat_count；拿不準的情況在上面已走規則 4。
    # 例外（Q3）：拿工具一次就好；鎖附只乘鎖附那一格，改成建議
    applied = {i for i, (_p, a) in enumerate(rows) if a is not None}
    withheld = applied & frozenset(_screw_fix_rows(parsed))
    tools = handles_tool & (applied - withheld - unchosen)
    return suggest_repeat(note("2", applied - withheld - unchosen - tools, "other_motion_not_applied", withheld=withheld, tools=tools,
                               unchosen=unchosen), withheld, "")


class ImportRowsNotFound(Exception):
    """要建空白草稿的匯入列不存在，或不屬於綁定這份工時表的匯入。"""

    def __init__(self, ids: Sequence[uuid.UUID]) -> None:
        super().__init__(", ".join(sorted(str(i) for i in ids)))
        self.ids = list(ids)


async def add_blank_import_drafts(
    session: AsyncSession, worksheet_id: uuid.UUID, import_row_ids: Sequence[uuid.UUID], *, actor: str,
    user: CurrentUser,
) -> list[WiDraftRow]:
    """為沒有產生草稿的 Excel 列建空白草稿（ADR-038 W5）。由後端建：帶 import_row_id 與出處，cycle 是佔位，
    `parse_snapshot.complete=False`——人沒補齊格位前不能確認並寫入（`ROWS_BLOCKED`／`parse_incomplete`），也納入過期判斷。

    已經有草稿的列跳過（重按不會重複建）。只接受綁定這份工時表、且 `user` 看得到的匯入的列
    （匯入批次是個人暫存：上傳者或 approver／admin；別人的批次視同不存在）。
    """
    from ddm_v2.models.v2.import_staging import ExcelImport
    from ddm_v2.services.v2.access_rules import import_visible

    wanted = list(dict.fromkeys(import_row_ids))
    rows = list(
        (
            await session.execute(
                select(ImportRow)
                .join(ExcelImport, ExcelImport.id == ImportRow.import_id)
                .where(ImportRow.id.in_(wanted), ExcelImport.worksheet_id == worksheet_id)
            )
        ).scalars()
    )
    imports = {i.id: i for i in (await session.execute(
        select(ExcelImport).where(ExcelImport.id.in_({r.import_id for r in rows})))).scalars()}
    visible = {iid: await import_visible(session, user, rec) for iid, rec in imports.items()}
    rows = [r for r in rows if visible.get(r.import_id)]
    found = {r.id for r in rows}
    if missing := [i for i in wanted if i not in found]:
        raise ImportRowsNotFound(missing)
    await session.execute(select(MostWorksheet.id).where(MostWorksheet.id == worksheet_id).with_for_update())
    have = set(
        (
            await session.execute(
                select(WiDraftRow.import_row_id).where(
                    WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.import_row_id.in_(wanted)
                )
            )
        ).scalars()
    )
    todo = sorted((r for r in rows if r.id not in have), key=lambda r: r.source_row_no)
    if not todo:
        return []
    items: list[WiDraftCreateItem] = []
    snapshots: list[dict[str, Any]] = []
    for r in todo:
        nd = r.normalized_data or {}
        desc = str(nd.get("description") or "").strip()
        group = str(nd.get("wi_group") or "").strip() or desc
        given = nd.get("hand") if nd.get("hand") in ("LH", "RH", "BH") else None
        (said,) = hands_of_rows(desc, [None])
        hand = given or said
        content = WiDraftContent(
            hand=hand, wi_group=group[:WI_GROUP_MAX] or None, narrative=desc[:2000] or None, cycle=PLACEHOLDER_CYCLE
        )
        items.append(WiDraftCreateItem(content=content, group_key=str(uuid.uuid4())))
        snapshots.append({
            "complete": False,
            "issues": ["blank_from_import"],
            "cycle_hash": cycle_hash(content.model_dump(mode="json")["cycle"]),
            "ai_status": "none",
            "action_id": None,
            "routing_status": None,
            "wi_group_truncated": len(group) > WI_GROUP_MAX,
            "hand": {"source": "given" if given else "sentence" if hand else None, "said": said, "unclear": said is None and mentions_hand(desc)},
            "import_input_hash": r.input_hash,
            "source_text": desc[:MAX_SOURCE_TEXT] or None,
        })
    return await add_drafts(
        session, worksheet_id, items, source="imported", actor=actor,
        import_row_ids=[r.id for r in todo], parse_snapshots=snapshots,
    )


# ════════ 物件文字 → 詞彙（候選物件，ADR-040 D2，V2）════════
# 解析得到的目標物／從哪裡／到哪裡／元件文字，對到正式主數據或建成這個 SKU 的候選物件，填進草稿的詞彙欄。
# 文字來源：規則解析的 plan roles（object／from_location／destination），或外部 AI 的 motion_labels
# （object_text；新 bundle 起另有 from_text／to_text／component_text）。label 的 `*_inferred` 一律是 MOST 以原句判斷的結果
# （`mapper.is_inferred`），不是模型自報。
# 每列 parse_snapshot["objects"] 記下 {欄位: {text, vocab_id, candidate}}，給審核與歸區畫面顯示來源。
# AI 推定的從哪裡／到哪裡（句子沒寫）不連詞彙、不建候選，只記在 parse_snapshot["dropped_inferred"] = {from?, to?}（ADR-043 D4）。
# 同名物件不分類別找（ADR-043 D5）；找到的類別不是這一格可選的（例：目標物格對到地點）→ 不連、不另建，
# 記在 parse_snapshot["kind_mismatch"] = {格: {text, vocab_id, kind}}，由人改類別或改選。

_LINK_FIELDS: tuple[tuple[str, str, str], ...] = (
    # (草稿欄位, plan role, AI label 文字鍵)
    ("object_vocab_id", "object", "object_text"),
    ("from_vocab_id", "from_location", "from_text"),
    ("to_vocab_id", "destination", "to_text"),
    ("component_vocab_id", "component", "component_text"),
)


def _role_key(field: str) -> str:
    """草稿欄位 → `parse_snapshot.dropped_inferred` 的鍵（`from_vocab_id` → `from`）。"""
    return field.removesuffix("_vocab_id")


def _role_text(action: Any, role: str) -> str | None:
    rv = (getattr(action, "roles", None) or {}).get(role)
    t = getattr(rv, "text", None) if rv is not None else None
    return (t or "").strip() or None


async def link_parsed_objects(
    session: AsyncSession, worksheet_id: uuid.UUID, parsed: list[ParsedDraft], result: ParseRunResult, *, ai_status: str,
) -> list[ParsedDraft]:
    from ddm_v2.services.v2 import vocab_candidate_service as cand

    sku_id = await cand.sku_of_worksheet(session, worksheet_id)
    if sku_id is None:
        return parsed
    actions = {a.action_id: a for a in result.plan.actions}
    labels = {
        lb.get("action_id"): lb for lb in ((result.provenance or {}).get("motion_labels") or []) if isinstance(lb, dict)
    }
    from_ai = ai_status == "ai_service"
    out: list[ParsedDraft] = []
    for p in parsed:
        aid = p.snapshot.get("action_id") or ""
        action, label = actions.get(aid), labels.get(aid) or {}
        update: dict[str, Any] = {}
        seen: dict[str, Any] = {}
        dropped: dict[str, str] = {}
        mismatch: dict[str, Any] = {}
        for field, role, label_key in _LINK_FIELDS:
            if getattr(p.item.content, field) is not None:
                continue  # 已有值（例：規則解析已連到詞彙）不覆蓋
            text = _role_text(action, role) if action is not None else None
            from_label = False
            if not text:
                raw = label.get(label_key)
                text = raw.strip() or None if isinstance(raw, str) else None
                from_label = text is not None
            if not text:
                continue
            # 句子沒寫、AI 推定的位置（MOST 以原句判斷）：不採用、不建候選，只記在快照供稽核（ADR-043 D4）
            if from_label and label.get(label_key.replace("_text", "_inferred")) is True:
                dropped[_role_key(field)] = text[:200]
                continue
            source = "ai" if from_ai else "rule"
            item, other = await cand.resolve_for_field(session, sku_id=sku_id, field=field, text=text, source=source)
            if other is not None:
                mismatch[_role_key(field)] = {"text": text[:200], "vocab_id": str(other.id), "kind": other.kind}
                continue
            if item is None:
                continue
            update[field] = item.id
            seen[field] = {"text": text[:200], "vocab_id": str(item.id), "candidate": item.status == "candidate"}
        snapshot = {**p.snapshot, **({"dropped_inferred": dropped} if dropped else {}),
                    **({"kind_mismatch": mismatch} if mismatch else {})}
        if not update:
            out.append(p if snapshot == p.snapshot else ParsedDraft(item=p.item, candidates=p.candidates,
                                                                     snapshot=snapshot))
            continue
        # 解析時的敘述是在還沒有詞彙前組的（物件位置是「目標物」佔位字）：連上詞彙後清掉，
        # 讓畫面用詞彙名重組預覽句；寫入工時表時後端一律依 cycle 與詞彙重建（BL-ENG-27 驗收）
        content = p.item.content.model_copy(update={**update, "narrative": None})
        out.append(ParsedDraft(item=p.item.model_copy(update={"content": content}), candidates=p.candidates,
                               snapshot={**snapshot, "objects": seen}))
    return out
