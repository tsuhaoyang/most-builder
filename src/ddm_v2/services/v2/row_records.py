"""每列的處理紀錄（ADR-041 §3）：唯一的寫入入口。

- `record()`：同一交易內 upsert `row_stages`（目前狀態）＋append `row_events`（歷史）。
- `record_deleted()`：列被刪——刪 `row_stages`、追加 `delete` 事件；歷史保留到工時表被刪。
- `diff()`：兩份列內容的差異 `{欄位: [前, 後]}`（只記有改的；`human_edit`／`level` 的 changes）。

紀錄的是「已經發生的事」；「現在的條件」（未歸區、計算過期…）在讀取時另外算，不存（ADR-041 §3.2 D4）。
detail 與 changes 有大小上限（DB CHECK）；超過時截短並標 `truncated`，不讓紀錄拖垮主流程的交易。
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.row_record import RowEvent, RowStage

Stage = Literal["input", "parse", "link", "compute", "human_edit", "confirm", "level", "approve"]
Outcome = Literal["done", "failed", "degraded", "skipped", "stale"]
SYSTEM = "system"
# DB CHECK：detail ≤ 8192、changes＋detail ≤ 16384（以 jsonb 文字計）。這裡用 jsonb 文字的格式量，並留餘裕
MAX_DETAIL_BYTES = 6000
MAX_CHANGES_BYTES = 9000
_MAX_VALUE_CHARS = 300


class RowIdTaken(Exception):
    """列 id 已屬於別的工時表（前端送來的 id 不能借用別人的處理紀錄）。"""

    def __init__(self, row_ids: list[uuid.UUID]) -> None:
        self.row_ids = row_ids
        super().__init__(f"{len(row_ids)} 個列 id 已屬於別的工時表")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _jsonable(v: Any) -> Any:
    """轉成可存進 JSONB 的值（UUID、datetime、Decimal → 字串／數字），並去掉 JSONB 不收的 NUL。"""
    text = json.dumps(v, ensure_ascii=False, default=str).replace("\\u0000", "")
    return json.loads(text)


def _size(v: Any) -> int:
    # jsonb::text 在 `:` 與 `,` 後各有一個空白：用同樣的格式量，才不會在 DB CHECK 才超限
    return len(json.dumps(v, ensure_ascii=False, default=str, separators=(", ", ": ")).encode())


def _clip(v: Any) -> Any:
    """單一值過長就截短（字串）或改成摘要（大物件）。"""
    if isinstance(v, str) and len(v) > _MAX_VALUE_CHARS:
        return v[:_MAX_VALUE_CHARS] + "…"
    if isinstance(v, (dict, list)) and _size(v) > 2000:
        return {"truncated": True, "bytes": _size(v)}
    return v


def _bounded(d: Mapping[str, Any] | None, limit: int) -> dict[str, Any] | None:
    if d is None:
        return None
    out = {k: _clip(v) for k, v in _jsonable(dict(d)).items()}
    if _size(out) <= limit:
        return out
    return {"truncated": True, "keys": sorted(out)[:50]}


def diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, list[Any]]:
    """`{欄位: [前, 後]}`，只列有改的欄位（值以 JSON 比較，UUID／數字型別差異不算改）。"""
    def norm(v: Any) -> Any:
        return json.loads(json.dumps(v, ensure_ascii=False, sort_keys=True, default=str))

    out: dict[str, list[Any]] = {}
    num = (int, float)
    for k in sorted(set(before) | set(after)):
        a, b = norm(before.get(k)), norm(after.get(k))
        # 1 與 1.0 不算改；布林與數字不混為一談（True == 1 在 Python 裡成立）
        if (isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool)
                and float(a) == float(b)):
            continue
        if isinstance(a, bool) != isinstance(b, bool):
            out[k] = [a, b]
            continue
        if a != b:
            out[k] = [a, b]
    return out


async def record(
    session: AsyncSession,
    *,
    row_id: uuid.UUID,
    worksheet_id: uuid.UUID,
    stage: Stage,
    outcome: Outcome,
    actor: str,
    fingerprint: str | None = None,
    ref_id: uuid.UUID | None = None,
    detail: Mapping[str, Any] | None = None,
    changes: Mapping[str, Any] | None = None,
    at: datetime | None = None,
    touch_stage: bool = True,
) -> None:
    """記一筆事件，並更新這一列在該階段的現況（`row_stages`）。

    `touch_stage=False`：只追加事件、不動現況。給「不是這個階段本身的工作」的註記用（例：已核對不認得的代碼——
    人看過了、內容沒改，不該蓋掉上一次真正修改的人與時間，也不該讓這列在步驟列上多一個「人工修改」的點）。
    呼叫端須自己確認列屬於這份工時表（這條路徑沒有 `row_stages` 的跨工時表防護）。
    """
    if not actor:
        raise ValueError("row record needs an actor (employee number, or row_records.SYSTEM)")
    when = at or _now()
    det = _bounded(detail or {}, MAX_DETAIL_BYTES) or {}
    values = dict(row_id=row_id, worksheet_id=worksheet_id, stage=stage, outcome=outcome, actor=actor,
                  occurred_at=when, fingerprint=fingerprint, ref_id=ref_id, detail=det, detail_version=1)
    if touch_stage:
        stmt = pg_insert(RowStage).values(**values)
        # 只更新同一份工時表的紀錄（不把別張工時表的列搬過來）；worksheet_id 不在更新欄位內
        stmt = stmt.on_conflict_do_update(
            index_elements=[RowStage.row_id, RowStage.stage],
            set_={k: stmt.excluded[k] for k in ("outcome", "actor", "occurred_at", "fingerprint", "ref_id", "detail",
                                                 "detail_version")},
            where=RowStage.worksheet_id == stmt.excluded.worksheet_id,
        ).returning(RowStage.row_id)
        if (await session.execute(stmt)).first() is None:
            raise RowIdTaken([row_id])
    session.add(RowEvent(row_id=row_id, worksheet_id=worksheet_id, stage=stage, outcome=outcome, actor=actor,
                         occurred_at=when, changes=_bounded(changes, MAX_CHANGES_BYTES) if changes else None,
                         detail=det, detail_version=1))


async def assert_row_ids_free(session: AsyncSession, worksheet_id: uuid.UUID, row_ids: Iterable[uuid.UUID]) -> None:
    """這些列 id 沒有被別的工時表的紀錄或草稿用掉（新列的 id 由前端產生，要先擋）。"""
    from ddm_v2.models.v2.wi_draft import WiDraftRow

    ids = list(row_ids)
    if not ids:
        return
    taken = set((await session.execute(
        select(RowStage.row_id).where(RowStage.row_id.in_(ids), RowStage.worksheet_id != worksheet_id)
    )).scalars())
    taken |= set((await session.execute(
        select(WiDraftRow.id).where(WiDraftRow.id.in_(ids), WiDraftRow.worksheet_id != worksheet_id)
    )).scalars())
    if taken:
        raise RowIdTaken(sorted(taken, key=str))


async def record_many(
    session: AsyncSession, rows: Iterable[tuple[uuid.UUID, uuid.UUID]], *, stage: Stage, outcome: Outcome, actor: str,
    detail: Mapping[str, Any] | None = None,
) -> None:
    """同一個階段一次記多列（例：核准、工序關係存檔）。rows：(row_id, worksheet_id)。"""
    for row_id, ws_id in rows:
        await record(session, row_id=row_id, worksheet_id=ws_id, stage=stage, outcome=outcome, actor=actor,
                     detail=detail)


async def record_deleted(
    session: AsyncSession, *, row_ids: Iterable[uuid.UUID], worksheet_id: uuid.UUID, actor: str,
    detail: Mapping[str, Any] | None = None,
) -> None:
    ids = list(row_ids)
    if not ids:
        return
    if not actor:
        raise ValueError("row record needs an actor")
    await session.execute(delete(RowStage).where(RowStage.row_id.in_(ids), RowStage.worksheet_id == worksheet_id))
    when = _now()
    det = _bounded(detail or {}, MAX_DETAIL_BYTES) or {}
    for rid in ids:
        session.add(RowEvent(row_id=rid, worksheet_id=worksheet_id, stage="delete", outcome="done", actor=actor,
                             occurred_at=when, detail=det, detail_version=1))


async def stages_of(
    session: AsyncSession, worksheet_id: uuid.UUID, row_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, dict[str, RowStage]]:
    ids = list(row_ids)
    out: dict[uuid.UUID, dict[str, RowStage]] = {}
    if not ids:
        return out
    for s in (await session.execute(
        select(RowStage).where(RowStage.row_id.in_(ids), RowStage.worksheet_id == worksheet_id)
    )).scalars():
        out.setdefault(s.row_id, {})[s.stage] = s
    return out


async def events_of(
    session: AsyncSession, worksheet_id: uuid.UUID, row_id: uuid.UUID, *, limit: int = 200,
) -> list[RowEvent]:
    return list((await session.execute(
        select(RowEvent).where(RowEvent.row_id == row_id, RowEvent.worksheet_id == worksheet_id)
        .order_by(RowEvent.occurred_at.desc(), RowEvent.id.desc())
        .limit(limit)
    )).scalars())
