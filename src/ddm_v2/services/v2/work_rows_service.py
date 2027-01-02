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
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, get_args

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostCycle, MostWorksheet, ProcessVersion, WiRow
from ddm_v2.schemas.v2.wi_draft import DismissableHint
from ddm_v2.services.v2 import object_count_plan as ocp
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
    """這一列沒有這個可略過的提示（409，DomainError 家族，由全域處理器轉信封）。"""

    def __init__(self, code: str) -> None:
        super().__init__(f"這一列沒有可略過的提示：{code}", detail={"code": ErrorCode.CONFLICT})


class AdoptNotPossible(ConflictError):
    """不能採用「這一句做 N 次」，或畫面看到的列和現在不同（409）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, detail={"code": ErrorCode.CONFLICT})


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
                      content={**{k: r.get(k) for k in (*rc.LOCATION_FIELDS, "distance_status")},
                               "cycle": (r.get("cycle") or {}).get("slot_inputs")},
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
    review = 0  # 只有審核提示（不擋確認）、沒有擋下問題的草稿（ADR-041 追記 2026-12-30）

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

    written = [(r["source_group_key"], uuid.UUID(r["wi_row_id"]), {**{k: r.get(k) for k in _WRITTEN_FIELDS},
                                                                  "cycle": (r.get("cycle") or {}).get("slot_inputs")}) for r in read["rows"] if r.get("source_group_key")]
    sentences = await _load_sentences(session, worksheet_id, drafts, written, {k: s.text for k, s in sources.items()}, ctx)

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
        view = rc.draft_view(d, stages.get(d.id), edited, sentences.facts)
        src = sources[d.id]
        issues = rc.checks(view, ctx)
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
            "issues": tally(issues, draft=True),
            "object_count_plan": plan_json(plan) if (plan := sentences.plan_at(d)) is not None else None,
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
        ctx = replace(await rc.build_context(session, ws, pv), recomputed=True)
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
_SNAPSHOT_HINTS: dict[str, rc.Specification] = {s.code: s for s in (rc.NameFragment(), rc.HandUnclear(), rc.HandDiffers())}


async def dismiss_hint(session: AsyncSession, worksheet_id: uuid.UUID, row_id: uuid.UUID, code: str, *,
                       actor: str) -> bool:
    """「略過」提示（ADR-049 A4、2026-12-31 追記）：把提示代碼記進 `parse_snapshot.dismissed`，之後該列不再顯示這個提示。

    與「已核對」（`review_ai_unknown_code`）的差別：略過**不算**人改過內容——不寫 `changes`，所以不會讓
    `ai_unknown_code` 被放行，也不會讓其他提示（`ai_semantic_mismatch` 等）一併消失。處理紀錄只留一筆 detail。
    略過會算「人動過這一列」（`updated_by`）：同一個 Excel 列重新解析時不再取代這一列。
    回傳 True＝這次新記錄；False＝早已略過（冪等）。只有草稿、且這一列真的有這個提示才能略過；沒有 → `NoSuchHint`（409）。
    `repeat_suggestion` 看解析快照；`object_count`、`pick_missing`、`multi_pickup` 看目前內容，所以手動新增的草稿（`parse_snapshot` 為空）也能略過，
    這時快照只有 `dismissed` 一個鍵（沒有 `cycle_hash`，不會被當成「解析不完整」）。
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
    dismissed = [x for x in (snap.get("dismissed") or []) if isinstance(x, str)]
    if code in dismissed:
        return False
    if code == rc.MultiPickup.code:
        present = rc.picks_multiple(d.content)
    elif code in (rc.ObjectCount.code, rc.PickMissing.code):  # 看同一句所有列目前的內容，不在快照裡
        ws, pv = await _ws_pv(session, worksheet_id)
        ctx = await rc.build_context(session, ws, pv)
        sentences = await _sentences_of(session, worksheet_id, d.group_key, ctx)
        check = rc.ObjectCount().check if code == rc.ObjectCount.code else rc.PickMissing().check
        present = check(rc.draft_view(d, hints=sentences.facts), ctx) is not None
    elif code in _SNAPSHOT_HINTS:
        ws, pv = await _ws_pv(session, worksheet_id)
        edited = await rc.substantive_edits(session, worksheet_id, [d.id])
        present = _SNAPSHOT_HINTS[code].check(rc.draft_view(d, edited=edited), await rc.build_context(session, ws, pv)) is not None
    else:
        present = isinstance(snap.get(code), dict)
    if not present:
        raise NoSuchHint(code)
    snap["dismissed"] = [*dismissed, code]
    d.parse_snapshot = snap
    await rr.record(session, row_id=row_id, worksheet_id=worksheet_id, stage="human_edit", outcome="done", actor=actor,
                    detail={"dismissed_hint": code}, touch_stage=False)
    # 人動過這一列：重新解析同一個 Excel 列時不再整列取代（add_parsed_drafts 以 updated_by 判斷）
    d.updated_by = actor
    d.updated_at = datetime.now(timezone.utc)
    return True


_NAMED_FIELDS = ("object_vocab_id", "from_vocab_id", "to_vocab_id", "component_vocab_id")  # 名稱用來看懂句子；第一個是目標物
_WRITTEN_FIELDS = ("hand", "object_vocab_id", "frequency", "from_vocab_id", "to_vocab_id", "simo_group_id")
WrittenRow = tuple[str, uuid.UUID, dict[str, Any]]  # （group_key, id, `ocp.Member.content` 要的欄位）


@dataclass(frozen=True)
class _Sentences:
    """寫了數量的句子（同一次解析＝同 `group_key`）的判斷結果；沒有數量的句子不在裡面。"""

    plans: dict[str, ocp.Plan]
    facts: rc.QuantityFacts

    def plan_at(self, d: WiDraftRow) -> ocp.Plan | None:
        """「採用：這一句做 N 次」會改哪些列；清單預覽與實際採用共用。只有掛採用鈕的那一列有。"""
        plan = self.plans.get(d.group_key)
        return plan if plan is not None and plan.origin == d.id else None


def plan_json(plan: ocp.Plan) -> dict[str, Any]:
    return {"n": plan.n, "changed": list(plan.changed),
            "kept": [{"row_id": i, "reason": why} for i, why in plan.kept.items()]}


def _dict(v: Any) -> dict[str, Any]:
    """快照是 JSONB，型別不可信：不是物件就當空的。"""
    return v if isinstance(v, dict) else {}


async def _load_sentences(session: AsyncSession, worksheet_id: uuid.UUID, drafts: Sequence[WiDraftRow],
                          written: Iterable[WrittenRow], texts: dict[uuid.UUID, str | None], ctx: rc.CheckContext) -> _Sentences:
    """先依 `group_key` 建索引，只處理寫了數量的句子；都沒有就不查處理紀錄與詞彙。`drafts`：這些句子未寫入的草稿。"""
    by_key: dict[str, list[WiDraftRow]] = {}
    for d in drafts:
        by_key.setdefault(d.group_key, []).append(d)
    text_of = {key: next((t for d in ds if (t := texts.get(d.id))), "") for key, ds in by_key.items()}
    quantity = {d.id: _dict(_dict(d.parse_snapshot).get("quantity")) for d in drafts}
    withheld = {d.group_key for d in drafts if quantity[d.id].get("reason") in ocp.WITHHELD_FIX}
    tool_rows = frozenset(d.id for d in drafts if quantity[d.id].get("reason") == ocp.TOOL_ROWS_UNSURE)
    unsure = {d.group_key for d in drafts if d.id in tool_rows}
    wordings = {key: ocp.Wording(text) for key, text in text_of.items()}  # 一次清單每句只判讀一次
    wanted = {key for key, ds in by_key.items()
              if key in withheld or key in unsure or any(isinstance(_dict(d.parse_snapshot).get(rc.RepeatSuggestion.code), dict) for d in ds)
              or wordings[key].may_remind}
    group = [d for d in drafts if d.group_key in wanted]
    freq, repeat = await rc.quantity_edits(session, worksheet_id, [d.id for d in group])
    done: dict[str, list[WrittenRow]] = {}
    for r in written:
        if r[0] in wanted:
            done.setdefault(r[0], []).append(r)
    names = await _vocab_names(session, [_dict(d.content).get(f) for d in group for f in _NAMED_FIELDS]
                               + [r[2]["object_vocab_id"] for rs in done.values() for r in rs], ctx)

    def named(content: dict[str, Any], snap: dict[str, Any], f: str) -> tuple[str, ...]:
        """詞彙的名稱，加上解析時的文字（連到的詞彙沒被人換掉才算；類別放不下而沒連的，文字仍看得出是什麼）。"""
        oid = str(content.get(f) or "")
        seen = _dict(_dict(snap.get("objects")).get(f)) if oid else _dict(_dict(snap.get("kind_mismatch")).get(f.removesuffix("_vocab_id")))
        said = seen.get("text") if not oid or seen.get("vocab_id") == oid else None
        return ocp.names_of([*names.get(oid, ()), said])

    def of_draft(d: WiDraftRow) -> ocp.Member:
        c, snap = _dict(d.content), _dict(d.parse_snapshot)
        # 鎖附的建議（`repeat_suggestion`）說的是同一件事：略過它也算看過
        skips = {rc.ObjectCount.code, *([rc.RepeatSuggestion.code] if rc.is_screw_fix(c) else [])}
        dismissed = snap.get("dismissed")
        return ocp.Member(d.id, c, frequency_touched=d.id in freq, repeat_touched=d.id in repeat,
                          dismissed=isinstance(dismissed, list) and any(x in skips for x in dismissed if isinstance(x, str)),
                          names=named(c, snap, "object_vocab_id"),
                          other_names=tuple(n for f in _NAMED_FIELDS[1:] for n in named(c, snap, f)))

    plans, notes = {}, {}
    missing: dict[uuid.UUID, dict[str, Any]] = {}
    for key in wanted:
        members = [*(ocp.Member(r[1], r[2], written=True, names=ocp.names_of(names.get(str(r[2]["object_vocab_id"] or ""), ())))
                     for r in done.get(key, ())), *(of_draft(d) for d in by_key[key])]
        reading = ocp.read(members, wordings[key], excel=next((q["excel"] for d in by_key[key] if "excel" in (q := quantity[d.id])), None),
                           withheld=key in withheld, canonical=ctx.locator.canonical if ctx.locator else lambda v: v,
                           kind_of=ctx.locator.kind_of if ctx.locator else lambda _v: None, tool_rows=tool_rows)
        notes.update(reading.notes)
        if reading.missing is not None and not any(rc.PickMissing.code in (_dict(d.parse_snapshot).get("dismissed") or []) for d in by_key[key]):
            missing.update([reading.missing])
        if reading.plan is not None:
            plans[key] = reading.plan
    return _Sentences(plans, rc.QuantityFacts(freq, repeat, notes, missing))


async def _vocab_names(session: AsyncSession, ids: Iterable[Any], ctx: rc.CheckContext) -> dict[str, tuple[str, ...]]:
    """詞彙的中英名稱（合併過的連保留者的名稱一起算）。"""
    canon = ctx.locator.canonical if ctx.locator is not None else lambda v: v
    want = {uuid.UUID(str(i)) for i in ids if i}
    if not want:
        return {}
    rows = {r.id: (r.name_zh, r.name_en) for r in (await session.execute(
        select(WorkVocabItem.id, WorkVocabItem.name_zh, WorkVocabItem.name_en)
        .where(WorkVocabItem.id.in_(want | {canon(v) for v in want})))).all()}
    return {str(v): tuple(x for i in (v, canon(v)) for x in rows.get(i, ()) if x) for v in want}


async def _sentences_of(session: AsyncSession, worksheet_id: uuid.UUID, group_key: str, ctx: rc.CheckContext) -> _Sentences:
    """一句：同一份工時表、同 `group_key` 的全部列（含已寫入）。"""
    group = list((await session.execute(_open_group(worksheet_id, group_key))).scalars())
    written = [(group_key, r.id, {"hand": r.hand, "object_vocab_id": r.object_vocab_id, "frequency": r.frequency, "cycle": r.slot_inputs,
                                 "from_vocab_id": r.from_vocab_id, "to_vocab_id": r.to_vocab_id, "simo_group_id": r.simo_group_id})
               for r in (await session.execute(
                   select(WiRow.id, WiRow.hand, WiRow.object_vocab_id, WiRow.frequency, WiRow.from_vocab_id, WiRow.to_vocab_id,
                          WiRow.simo_group_id, MostCycle.slot_inputs)
                   .outerjoin(MostCycle, MostCycle.wi_row_id == WiRow.id)
                   .where(WiRow.worksheet_id == worksheet_id, WiRow.source_group_key == group_key).order_by(WiRow.seq_no))).all()]
    texts = {k: s.text for k, s in (await draft_source_texts(session, group)).items()}
    return await _load_sentences(session, worksheet_id, group, written, texts, ctx)


def _open_group(worksheet_id: uuid.UUID, group_key: str) -> Any:
    return (select(WiDraftRow).where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.group_key == group_key,
                                     WiDraftRow.status.in_(OPEN_STATUSES))
            .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at, WiDraftRow.id))


async def adopt_object_count(session: AsyncSession, worksheet_id: uuid.UUID, row_id: uuid.UUID, *,
                             expected_row_ids: set[uuid.UUID], actor: str) -> ocp.Plan:
    """採用「這一句做 N 次」：原列與同一次解析中同一個物件的草稿列一起改（規則見 `object_count_plan`）。

    N 由後端從這一句的原話讀出來，不由前端指定。`expected_row_ids`＝畫面上說會改的列；與現在算出來的不同（別人剛改過）→ 409，一列都不改。
    全部在呼叫端的同一個交易：任何一列失敗就整筆回滾。先鎖工時表、再依固定順序鎖草稿（同 `confirm_all`）；工時表用
    NO KEY UPDATE：與確認、解析寫入互斥，但不擋單列修改寫處理紀錄時的外鍵檢查，避免互等。
    """
    from ddm_v2.services.v2 import wi_draft_service as wd

    ws = (await session.execute(select(MostWorksheet).where(MostWorksheet.id == worksheet_id)
                                .with_for_update(key_share=True).execution_options(populate_existing=True))
          ).scalar_one_or_none()
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    await wd.get_editable_worksheet(session, worksheet_id)  # 凍結 → NotEditable
    origin = await session.get(WiDraftRow, row_id)
    if origin is None or origin.worksheet_id != worksheet_id:
        raise RowNotFound(f"{worksheet_id}/{row_id}")
    group = list((await session.execute(_open_group(worksheet_id, origin.group_key).with_for_update()
                                        .execution_options(populate_existing=True))).scalars())
    if row_id not in {d.id for d in group}:
        raise wd.DraftStateConflict("已寫入工時表的列不能採用建議")
    _ws, pv = await _ws_pv(session, worksheet_id)
    await session.refresh(pv)
    await wd.get_editable_worksheet(session, worksheet_id)  # 拿到列鎖後再看一次：並行核准時前一次檢查可能已過期
    ctx = await rc.build_context(session, ws, pv)
    plan = (await _sentences_of(session, worksheet_id, origin.group_key, ctx)).plan_at(origin)
    if plan is None:
        raise AdoptNotPossible("這一列現在沒有可以直接採用的次數；請看這一列的說明後自行修改")
    if set(plan.changed) != expected_row_ids:
        raise AdoptNotPossible("這一句的列剛有變動，請看過最新內容後再採用")
    for d in group:
        if d.id in plan.changed:
            await wd.set_frequency(session, d, plan.n, actor=actor, adopted_from=row_id)
    await session.flush()
    return plan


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
