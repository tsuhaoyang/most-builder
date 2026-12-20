"""一次性清理 AI 推定的位置（ADR-043 D4，Howard 2026-12-20 核可）。

ADR-043 起，句子沒寫、AI 推定的「從哪裡／到哪裡」不採用（新解析已不寫入）。這支只補上線前已存的資料：

1. 待確認（pending）草稿，工時表版本仍是草稿：某格目前的詞彙就是解析當下連上的（`parse_snapshot.objects[f].vocab_id` 相同），
   而且是推定——舊快照標了 `inferred`，或拿這列的原句（`ai_parse_runs.raw_text`）以現行規則（`mapper.is_inferred`）判斷為推定——
   而且沒有人改過這一格（`row_events` 的 `human_edit` 沒動過該欄位）→ 清空該格，原文字移到 `parse_snapshot.dropped_inferred`，
   經 `row_records.record()` 記一筆 `system` 事件。之後只重算被清的草稿（同步更新 `cycle_hash`；工時表未釘設置版本時會釘到當下最新版，
   與使用者第一次算距離相同）。
2. 只由推定產生的候選物件（`candidate_source='ai_inferred'`）：清理後全域沒有任何引用（任何草稿、任何版本的工時表列、
   DSX 建議、BOM、歸區）→ 軟刪（`deleted_at`）。有引用的保留、來源不改。

已確認（confirmed）的草稿不動，只列出數量：它們會在下次「確認並寫入」時帶著原本的位置寫入，請先在畫面上檢查。
已寫入工時表（含已核准版本）的列不動。冪等，可重跑。鎖住要改的草稿列；仍建議離峰執行。

    PYTHONPATH=src DATABASE_URL=... python scripts/drop_inferred_locations.py [--apply]   # 不加 --apply：整段照做後回滾，只列出結果

正式庫跑 --apply 前先備份（`make db-backup`）。
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, select

from ddm_v2.ai_integration.mapper import is_inferred
from ddm_v2.database import get_session_maker
from ddm_v2.models.v2.ai_ops import AiParseRun
from ddm_v2.models.v2.bom import BomItem
from ddm_v2.models.v2.dsx_suggestion import WiRowDsxSuggestion
from ddm_v2.models.v2.row_record import RowEvent
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
from ddm_v2.models.v2.zone import SkuObjectZone
from ddm_v2.services.v2 import draft_distance_service as dds
from ddm_v2.services.v2 import row_records as rr

FIELDS = ("from_vocab_id", "to_vocab_id")
ROW_VOCAB_COLS = ("object_vocab_id", "from_vocab_id", "to_vocab_id", "tool_vocab_id", "component_vocab_id")


async def _human_edited_fields(s: Any, draft_id: uuid.UUID) -> set[str]:
    out: set[str] = set()
    for changes in (await s.execute(
        select(RowEvent.changes).where(RowEvent.row_id == draft_id, RowEvent.stage == "human_edit")
    )).scalars():
        out.update((changes or {}).keys())
    return out


async def _draft_worksheets(s: Any) -> set[uuid.UUID]:
    """工時表版本仍是草稿的工時表（凍結版本的草稿整份略過）。"""
    return set((await s.execute(
        select(MostWorksheet.id).join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
        .where(ProcessVersion.status == "draft")
    )).scalars())


async def _source_texts(s: Any, run_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not run_ids:
        return {}
    return dict((await s.execute(select(AiParseRun.id, AiParseRun.raw_text).where(AiParseRun.id.in_(run_ids)))).all())


def _is_inferred_now(o: dict[str, Any], field: str, sentence: str | None) -> bool:
    if o.get("inferred"):
        return True
    text = o.get("text")
    return bool(sentence and text) and is_inferred(text, sentence, role=field.removesuffix("_vocab_id"))


async def _clean_drafts(s: Any) -> dict[uuid.UUID, list[uuid.UUID]]:
    """回傳 {工時表 id: [被清的草稿 id]}。"""
    open_ws = await _draft_worksheets(s)
    drafts = (await s.execute(
        select(WiDraftRow).where(WiDraftRow.status == "pending", WiDraftRow.worksheet_id.in_(open_ws))
        .order_by(WiDraftRow.worksheet_id, WiDraftRow.sort_order, WiDraftRow.id).with_for_update()
    )).scalars().all() if open_ws else []
    sentences = await _source_texts(s, {d.ai_parse_run_id for d in drafts if d.ai_parse_run_id})
    touched: dict[uuid.UUID, list[uuid.UUID]] = {}
    for d in drafts:
        snap = dict(d.parse_snapshot or {})
        objs = dict(snap.get("objects") or {})
        content = dict(d.content or {})
        sentence = sentences.get(d.ai_parse_run_id) if d.ai_parse_run_id else None
        edited: set[str] | None = None
        dropped = dict(snap.get("dropped_inferred") or {})
        cleared: dict[str, list[Any]] = {}
        for f in FIELDS:
            o = objs.get(f) or {}
            cur = content.get(f)
            if not (cur and o.get("vocab_id") == str(cur) and _is_inferred_now(o, f, sentence)):
                continue
            if edited is None:
                edited = await _human_edited_fields(s, d.id)
            if f in edited:
                print(f"  略過 draft {d.id} {f}：人改過")
                continue
            dropped[f.removesuffix("_vocab_id")] = (o.get("text") or "")[:200]
            objs.pop(f)
            content[f] = None
            cleared[f] = [cur, None]
        if not cleared:
            continue
        touched.setdefault(d.worksheet_id, []).append(d.id)
        print(f"draft {d.id}（工時表 {d.worksheet_id}）：清空 {', '.join(cleared)}；推定文字 {dropped}")
        snap["objects"] = objs
        snap["dropped_inferred"] = dropped
        d.content = content
        d.parse_snapshot = snap
        await rr.record(s, row_id=d.id, worksheet_id=d.worksheet_id, stage="link", outcome="done", actor=rr.SYSTEM,
                        changes=cleared, detail={"reason": "adr043_drop_inferred", "fields": sorted(cleared)},
                        touch_stage=False)
    return touched


async def _recompute(s: Any, touched: dict[uuid.UUID, list[uuid.UUID]]) -> None:
    for ws_id, ids in sorted(touched.items(), key=lambda kv: str(kv[0])):
        print(f"工時表 {ws_id}：重算 {len(ids)} 列草稿的距離")
        await dds.compute_draft_distances(s, ws_id, actor=rr.SYSTEM, draft_ids=ids)


async def _confirmed_with_inferred(s: Any) -> int:
    rows = (await s.execute(select(WiDraftRow.parse_snapshot).where(WiDraftRow.status == "confirmed"))).scalars()
    return sum(1 for snap in rows
               if any(((snap or {}).get("objects") or {}).get(f, {}).get("inferred") for f in FIELDS))


async def _referenced(s: Any, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    used: set[uuid.UUID] = set()
    for col in ROW_VOCAB_COLS:
        c = getattr(WiRow, col)
        used.update(v for v in (await s.execute(select(c).where(c.in_(ids)))).scalars() if v)
    for col in (WiRowDsxSuggestion.from_vocab_id, WiRowDsxSuggestion.to_vocab_id, BomItem.component_vocab_id,
                SkuObjectZone.vocab_item_id):
        used.update(v for v in (await s.execute(select(col).where(col.in_(ids)))).scalars() if v)
    texts = [str(i) for i in ids]
    conds = [WiDraftRow.content[k].astext.in_(texts) for k in ROW_VOCAB_COLS]
    for content in (await s.execute(select(WiDraftRow.content).where(or_(*conds)))).scalars():
        for k in ROW_VOCAB_COLS:
            v = (content or {}).get(k)
            if v in texts:
                used.add(uuid.UUID(v))
    return used


async def _clean_candidates(s: Any) -> int:
    cands = (await s.execute(
        select(WorkVocabItem).where(WorkVocabItem.status == "candidate", WorkVocabItem.candidate_source == "ai_inferred",
                                    WorkVocabItem.deleted_at.is_(None))
    )).scalars().all()
    if not cands:
        return 0
    used = await _referenced(s, [c.id for c in cands])
    n = 0
    now = datetime.now(timezone.utc)
    for c in cands:
        if c.id in used:
            print(f"  保留候選 {c.kind}「{c.name_zh}」：仍有引用")
            continue
        n += 1
        print(f"軟刪候選 {c.kind}「{c.name_zh}」（{c.id}）")
        c.deleted_at = now
        c.is_active = False
    return n


async def run(s: Any) -> tuple[dict[uuid.UUID, list[uuid.UUID]], int, int]:
    """整段清理（不 commit）：回傳 (被清的草稿, 軟刪的候選數, 帶推定位置的已確認草稿數)。"""
    touched = await _clean_drafts(s)
    await s.flush()
    await _recompute(s, touched)
    await s.flush()
    n = await _clean_candidates(s)
    return touched, n, await _confirmed_with_inferred(s)


async def main(apply: bool) -> None:
    # 不加 --apply 也整段照做（候選是否仍被引用要看清理後的草稿），最後回滾
    async with get_session_maker()() as s:
        touched, n, confirmed = await run(s)
        if apply:
            await s.commit()
        else:
            await s.rollback()
    verb = "已" if apply else "會"
    drafts = sum(len(v) for v in touched.values())
    print(f"{verb}清理 {len(touched)} 份工時表、{drafts} 列草稿；{verb}軟刪 {n} 個候選"
          + ("" if apply else "（加 --apply 才寫入）"))
    if confirmed:
        print(f"注意：{confirmed} 列已確認的草稿帶著 AI 推定的位置（不清），下次「確認並寫入」前請在畫面上檢查")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
