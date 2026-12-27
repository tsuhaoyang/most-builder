"""明確前置圖（ADR-046）：讀、整份取代、畫面位置、以及整份存檔／另存新檔共用的線存取。

模型：使用者先建 group（cub，同站）→ 在 group 裡建 atomic group（wcub，同一個人一口氣做完）→ 在圖上拉線；
每個動作（wi_row）直接存「要先做完哪些動作」（`wi_row_predecessors`）。系統只擋兩件事：環、atomic 的成員不在同一個
group（外加資料本身的完整性：列要屬於這份工時表、key 格式）。不自動連線、不建議、不清多餘線。

group／atomic 沿用 `level_entries.countersignature`（cubN）與 `worker_cub`（wcubN）存放，LB 匯出的 mappers 照舊讀。
本模組頂層不 import `worksheet_service`（它要 import 本模組）；需要它的函式在函式內 lazy import。
"""
from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ValidationError
from ddm_v2.models.v2.audit import WorkflowAuditLog
from ddm_v2.models.v2.worksheet import LevelEntry, MostWorksheet, ProcessVersion, WiRow, WiRowPredecessor
from ddm_v2.schemas.v2.precedence import (
    PrecedenceAtomic,
    PrecedenceEdge,
    PrecedenceGroup,
    PrecedenceLayout,
    PrecedenceLayoutPut,
    PrecedenceOut,
    PrecedencePut,
)
from ddm_v2.services.v2 import row_records as rr
from ddm_v2.services.v2.audit_service import log_audit
from ddm_v2.services.v2.worksheet_revision import bump_worksheet_revision

logger = logging.getLogger(__name__)

# layout 存檔的審計節流：距上次 precedence_layout_save 超過這段時間才再寫一筆
LAYOUT_AUDIT_INTERVAL = timedelta(minutes=10)

MODE_LEVEL: Literal["level"] = "level"
MODE_EXPLICIT: Literal["explicit"] = "explicit"

# cub／wcub 編號 1..8999：9000 以上是 LB 匯出合成 group（9000+seq_no）的保留區（validator E_GROUP_ID_RESERVED）
MAX_KEY_NUMBER = 8999
ROW_CARD_PREFIX = "row:"  # 畫面位置裡，沒有 group 的單一動作卡片的 key 前綴（後接 wi_row_id）
_CUB_RE = re.compile(r"cub([0-9]{1,4})")
_WCUB_RE = re.compile(r"wcub([0-9]{1,4})")

# explicit 模式不用的「排」欄位：存進 explicit 時清掉；group／atomic 與 offline／station_pin／general／machine 等屬性不動
_LEVEL_ONLY_FIELDS = ("level", "ascription", "parent_countersignature", "order_in_group", "number", "number_count")


class PrecedenceInvalid(ValidationError):
    """前置圖不合法（422，DomainError 家族）。`detail.code` 是 ErrorCode；其餘鍵視錯誤而定。"""

    def __init__(self, code: ErrorCode, message: str, **detail: Any) -> None:
        super().__init__(message, detail={"code": code, **detail})


# ───────────────────────── 純函式：檢查 ─────────────────────────


def _key_number(key: str, pattern: re.Pattern[str]) -> int | None:
    m = pattern.fullmatch(key)
    if m is None:
        return None
    n = int(m.group(1))
    return n if 1 <= n <= MAX_KEY_NUMBER else None


def find_cycle(edges: Iterable[tuple[uuid.UUID, uuid.UUID]]) -> list[uuid.UUID] | None:
    """回環上的節點（依序）；沒有環回 None。edge＝(wi_row_id, pred_wi_row_id)。自己連自己算環。"""
    succ: dict[uuid.UUID, list[uuid.UUID]] = {}
    for rid, pred in edges:
        succ.setdefault(pred, []).append(rid)
    state: dict[uuid.UUID, int] = {}  # 1＝在目前路徑上，2＝已走完
    for start in sorted(succ, key=str):
        if state.get(start):
            continue
        path: list[uuid.UUID] = [start]
        iters = [iter(sorted(succ.get(start, []), key=str))]
        state[start] = 1
        while iters:
            nxt = next(iters[-1], None)
            if nxt is None:
                state[path.pop()] = 2
                iters.pop()
                continue
            if state.get(nxt) == 1:
                return path[path.index(nxt):]
            if not state.get(nxt):
                state[nxt] = 1
                path.append(nxt)
                iters.append(iter(sorted(succ.get(nxt, []), key=str)))
    return None


def validate_graph(
    row_ids: set[uuid.UUID],
    edges: list[PrecedenceEdge],
    groups: list[PrecedenceGroup],
    atomics: list[PrecedenceAtomic],
) -> None:
    """只擋：key 格式／重複、列不屬於本工時表、同一列屬兩個 group／atomic、atomic 成員不在其 group、環。"""
    group_keys: set[str] = set()
    for g in groups:
        if _key_number(g.key, _CUB_RE) is None:
            raise PrecedenceInvalid(ErrorCode.PRECEDENCE_GROUP_INVALID, f"group 的 key 格式不對：{g.key}",
                                    key=g.key, reason="key_format")
        if g.key in group_keys:
            raise PrecedenceInvalid(ErrorCode.PRECEDENCE_GROUP_INVALID, f"group 的 key 重複：{g.key}",
                                    key=g.key, reason="duplicate_key")
        group_keys.add(g.key)
    atomic_keys: set[str] = set()
    for a in atomics:
        if _key_number(a.key, _WCUB_RE) is None:
            raise PrecedenceInvalid(ErrorCode.PRECEDENCE_GROUP_INVALID, f"atomic group 的 key 格式不對：{a.key}",
                                    key=a.key, reason="key_format")
        if a.key in atomic_keys:
            raise PrecedenceInvalid(ErrorCode.PRECEDENCE_GROUP_INVALID, f"atomic group 的 key 重複：{a.key}",
                                    key=a.key, reason="duplicate_key")
        atomic_keys.add(a.key)

    mentioned = {x for e in edges for x in (e.wi_row_id, e.pred_wi_row_id)}
    mentioned |= {m for g in groups for m in g.members} | {m for a in atomics for m in a.members}
    unknown = sorted(str(x) for x in mentioned - row_ids)
    if unknown:
        raise PrecedenceInvalid(ErrorCode.PRECEDENCE_ROW_UNKNOWN, f"有 {len(unknown)} 個 id 不屬於這份工時表",
                                wi_row_ids=unknown[:50])

    cub_of: dict[uuid.UUID, str] = {}
    for g in groups:
        for m in g.members:
            if m in cub_of:
                raise PrecedenceInvalid(ErrorCode.PRECEDENCE_GROUP_INVALID, f"動作 {m} 同時在 {cub_of[m]} 與 {g.key}",
                                        wi_row_id=str(m), reason="two_groups", keys=[cub_of[m], g.key])
            cub_of[m] = g.key
    seen_atomic: dict[uuid.UUID, str] = {}
    for a in atomics:
        for m in a.members:
            if m in seen_atomic:
                raise PrecedenceInvalid(ErrorCode.PRECEDENCE_GROUP_INVALID, f"動作 {m} 同時在 {seen_atomic[m]} 與 {a.key}",
                                        wi_row_id=str(m), reason="two_atomics", keys=[seen_atomic[m], a.key])
            seen_atomic[m] = a.key
        if a.group is None or a.group not in group_keys:
            raise PrecedenceInvalid(ErrorCode.ATOMIC_CROSS_GROUP, f"atomic group {a.key} 不在任何 group 裡",
                                    atomic=a.key, group=a.group)
        outside = sorted(str(m) for m in a.members if cub_of.get(m) != a.group)
        if outside:
            raise PrecedenceInvalid(ErrorCode.ATOMIC_CROSS_GROUP,
                                    f"atomic group {a.key} 有成員不在 {a.group}", atomic=a.key, group=a.group,
                                    wi_row_ids=outside[:50])

    cycle = find_cycle((e.wi_row_id, e.pred_wi_row_id) for e in edges)
    if cycle is not None:
        raise PrecedenceInvalid(ErrorCode.PRECEDENCE_CYCLE, f"前置關係繞成一圈，涉及 {len(cycle)} 個動作",
                                wi_row_ids=[str(x) for x in cycle])


# ───────────────────────── 存取：線 ─────────────────────────


async def load_edges(session: AsyncSession, worksheet_id: uuid.UUID) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(wi_row_id, pred_wi_row_id) 清單。"""
    res = await session.execute(
        select(WiRowPredecessor.wi_row_id, WiRowPredecessor.pred_wi_row_id)
        .where(WiRowPredecessor.worksheet_id == worksheet_id)
    )
    return [(a, b) for a, b in res.all()]


async def restore_edges(
    session: AsyncSession, worksheet_id: uuid.UUID, edges: Iterable[tuple[uuid.UUID, uuid.UUID]],
    keep_ids: set[uuid.UUID],
) -> None:
    """整份存檔「刪後以同 id 重建列」之後把線寫回（只寫兩端都還在的）。需在列已 flush 之後呼叫。"""
    dropped = 0
    for rid, pred in edges:
        if rid in keep_ids and pred in keep_ids:
            session.add(WiRowPredecessor(worksheet_id=worksheet_id, wi_row_id=rid, pred_wi_row_id=pred))
        else:
            dropped += 1
    if dropped:
        logger.info("worksheet %s 整份存檔：%d 條線因一端的列已不在而丟棄", worksheet_id, dropped)
    await session.flush()


async def copy_to_clone(
    session: AsyncSession, src: MostWorksheet, dst: MostWorksheet, new_id_of: dict[uuid.UUID, uuid.UUID],
) -> None:
    """另存新檔：線（舊→新列 id 對照）與畫面位置（`row:<id>` 的 key 換成新 id；cubN／wcubN 不變）。
    mode 與 group／atomic（level_entries）已由 clone 逐列複製。需在新列已 flush 之後呼叫。"""
    if src.precedence_mode == MODE_EXPLICIT:
        for rid, pred in await load_edges(session, src.id):
            if rid in new_id_of and pred in new_id_of:
                session.add(WiRowPredecessor(worksheet_id=dst.id, wi_row_id=new_id_of[rid], pred_wi_row_id=new_id_of[pred]))
    cards = (src.precedence_layout or {}).get("cards")
    if cards is not None:
        remapped: dict[str, Any] = {}
        for key, pos in cards.items():
            if key.startswith(ROW_CARD_PREFIX):
                try:
                    old_id = uuid.UUID(key[len(ROW_CARD_PREFIX):])
                except ValueError:
                    continue  # 舊資料裡壞掉的 key：略過，不讓另存新檔 500
                new_id = new_id_of.get(old_id)
                if new_id is None:
                    continue
                key = f"{ROW_CARD_PREFIX}{new_id}"
            remapped[key] = pos
        dst.precedence_layout = {"cards": remapped}
    await session.flush()


async def explicit_group_keys(
    session: AsyncSession, worksheet_id: uuid.UUID
) -> dict[uuid.UUID, tuple[str | None, str | None]]:
    """{wi_row_id: (countersignature, worker_cub)}：explicit 模式存檔時沿用的 group／atomic。"""
    res = await session.execute(
        select(LevelEntry.wi_row_id, LevelEntry.countersignature, LevelEntry.worker_cub)
        .where(LevelEntry.worksheet_id == worksheet_id)
    )
    return {rid: (cs, wc) for rid, cs, wc in res.all()}


def apply_explicit_level(rows: Iterable[Any], keys: dict[uuid.UUID, tuple[str | None, str | None]]) -> None:
    """explicit 模式的整份存檔：group／atomic 以既有值為準（前端送來的 countersignature／worker_cub 不採用），
    「排」欄位清空。新列（沒有既有值）不屬於任何 group。rows＝WiRowSaveIn（就地改它的 level）。"""
    for r in rows:
        cs, wc = keys.get(r.id, (None, None))
        lv = r.level
        lv.countersignature, lv.worker_cub = cs, wc
        lv.level = lv.ascription = lv.parent_countersignature = lv.order = lv.number = lv.number_count = None


# ───────────────────────── 讀 ─────────────────────────


def _natural(key: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Za-z_]*)(\d+)$", key)
    return (m.group(1), int(m.group(2)), key) if m else (key, 0, key)


def derive_groups_atomics(
    entries: Iterable[tuple[uuid.UUID, str | None, str | None]], seq_of: dict[uuid.UUID, int], *, cub_only: bool,
) -> tuple[list[PrecedenceGroup], list[PrecedenceAtomic]]:
    """由 level_entries 的 (wi_row_id, countersignature, worker_cub) 組出 group／atomic。

    `cub_only`：level 模式只認 `cub*`（sub 在新模型不存在，不當 group）。atomic 的 group 取第一個成員（依序號）的 cub；
    成員不在任何 cub、或跨 cub 時存檔會被 ATOMIC_CROSS_GROUP 擋下，使用者要先處理；
    成員跨 cub 的 atomic 會標 `mixed_groups=True`（前端據此提示「成員分散在不同 group」，而不是只看到沒歸屬）。
    """
    cs_members: dict[str, list[uuid.UUID]] = {}
    wc_members: dict[str, list[uuid.UUID]] = {}
    cub_of: dict[uuid.UUID, str] = {}
    for rid, cs, wc in sorted(entries, key=lambda t: seq_of.get(t[0], 0)):
        cs = (cs or "").strip()
        if cs and (not cub_only or cs.startswith("cub")):
            cs_members.setdefault(cs, []).append(rid)
            cub_of[rid] = cs
        wc = (wc or "").strip()
        if wc:
            wc_members.setdefault(wc, []).append(rid)
    groups = [PrecedenceGroup(key=k, members=m) for k, m in sorted(cs_members.items(), key=lambda kv: _natural(kv[0]))]
    atomics = [
        PrecedenceAtomic(
            key=k, group=cub_of.get(m[0]), members=m,
            mixed_groups=len({cub_of.get(x) for x in m}) > 1,
        )
        for k, m in sorted(wc_members.items(), key=lambda kv: _natural(kv[0]))
    ]
    return groups, atomics


async def derive_level_edges(
    session: AsyncSession, worksheet_id: uuid.UUID
) -> tuple[list[tuple[uuid.UUID, uuid.UUID]], str | None]:
    """level 模式：用現有投影（level gate、chain、傳遞縮減）推出等價的線。回 (edges, derive_issue)。

    edges＝(wi_row_id, pred_wi_row_id)。level 有錯、投影推不出來時回 ([], 錯誤碼)。
    """
    from ddm_v2.lb_projection.adapter import rows_from_worksheet
    from ddm_v2.lb_projection.precedence import PrecedenceError, project_precedence
    from ddm_v2.services.v2.worksheet_service import read_worksheet

    data = await read_worksheet(session, worksheet_id)
    try:
        _ids, edges = project_precedence(rows_from_worksheet(data))
    except PrecedenceError as pe:
        return [], pe.err.code
    return [(uuid.UUID(succ), uuid.UUID(pred)) for pred, succ in edges], None


async def assert_explicit_graph_valid(session: AsyncSession, worksheet_id: uuid.UUID) -> None:
    """核准 gate：explicit 工時表把 DB 裡的線與 group／atomic 再驗一次（`validate_graph`）。

    存檔路徑已各自驗過，但資料也可能被腳本、直接改庫或轉換流程弄出不合法的狀態；核准是凍結前最後一道。
    不合就丟 PrecedenceInvalid（422，既有錯誤碼）。level 模式不適用（走 R1–R9）。
    """
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None or ws.precedence_mode != MODE_EXPLICIT:
        return
    seq_of = {rid: seq for rid, seq in (await session.execute(
        select(WiRow.id, WiRow.seq_no).where(WiRow.worksheet_id == worksheet_id))).all()}
    entries = [(rid, cs, wc) for rid, cs, wc in (await session.execute(
        select(LevelEntry.wi_row_id, LevelEntry.countersignature, LevelEntry.worker_cub)
        .where(LevelEntry.worksheet_id == worksheet_id))).all()]
    groups, atomics = derive_groups_atomics(entries, seq_of, cub_only=False)
    edges = [PrecedenceEdge(wi_row_id=a, pred_wi_row_id=b) for a, b in await load_edges(session, worksheet_id)]
    validate_graph(set(seq_of), edges, groups, atomics)


async def read_precedence(session: AsyncSession, worksheet_id: uuid.UUID) -> PrecedenceOut:
    from ddm_v2.services.v2.worksheet_service import WorksheetNotFound

    ws = await session.get(MostWorksheet, worksheet_id, populate_existing=True)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    seq_of = {rid: seq for rid, seq in (await session.execute(
        select(WiRow.id, WiRow.seq_no).where(WiRow.worksheet_id == worksheet_id))).all()}
    entries = [(rid, cs, wc) for rid, cs, wc in (await session.execute(
        select(LevelEntry.wi_row_id, LevelEntry.countersignature, LevelEntry.worker_cub)
        .where(LevelEntry.worksheet_id == worksheet_id))).all()]
    explicit = ws.precedence_mode == MODE_EXPLICIT
    groups, atomics = derive_groups_atomics(entries, seq_of, cub_only=not explicit)
    derive_issue: str | None = None
    if explicit:
        pairs = await load_edges(session, worksheet_id)
    else:
        pairs, derive_issue = await derive_level_edges(session, worksheet_id)
    pairs.sort(key=lambda p: (seq_of.get(p[0], 0), seq_of.get(p[1], 0)))
    layout: PrecedenceLayout | None = None
    if ws.precedence_layout:
        try:
            layout = PrecedenceLayout.model_validate(ws.precedence_layout)
        except PydanticValidationError:
            logger.warning("worksheet %s 的 precedence_layout 不合 schema，回 None", worksheet_id)
    return PrecedenceOut(
        mode=MODE_EXPLICIT if explicit else MODE_LEVEL,
        edges=[PrecedenceEdge(wi_row_id=a, pred_wi_row_id=b) for a, b in pairs],
        groups=groups, atomics=atomics,
        layout=layout,
        revision_no=int(ws.revision_no or 1),
        derive_issue=derive_issue,
    )


# ───────────────────────── 寫 ─────────────────────────


async def write_explicit(
    session: AsyncSession, ws: MostWorksheet,
    edges: Iterable[tuple[uuid.UUID, uuid.UUID]],
    groups: Iterable[tuple[str, Iterable[uuid.UUID]]],
    atomics: Iterable[tuple[str, Iterable[uuid.UUID]]],
) -> None:
    """把整份前置圖寫成 explicit 模式（不檢查、不 bump revision；檢查與樂觀鎖由呼叫端負責）。

    - 取代 `wi_row_predecessors`。
    - group／atomic 寫進 level_entries 的 countersignature／worker_cub；清掉「排」欄位（level、ascription、
      parent_countersignature、order_in_group、number、number_count）。offline、station_pin、is_general、
      machine_unattended 等屬性不動。
    - `ws.precedence_mode='explicit'`。
    """
    cub_of = {m: key for key, members in groups for m in members}
    wc_of = {m: key for key, members in atomics for m in members}
    entries = {e.wi_row_id: e for e in (await session.execute(
        select(LevelEntry).where(LevelEntry.worksheet_id == ws.id).execution_options(populate_existing=True)
    )).scalars().all()}
    for rid in sorted((set(cub_of) | set(wc_of)) - set(entries), key=str):
        e = LevelEntry(id=uuid.uuid4(), wi_row_id=rid, worksheet_id=ws.id)  # 列沒有 level_entries 時補一筆（資料異常防護）
        session.add(e)
        entries[rid] = e
    for rid, e in entries.items():
        e.countersignature = cub_of.get(rid)
        e.worker_cub = wc_of.get(rid)
        for f in _LEVEL_ONLY_FIELDS:
            setattr(e, f, None)
    await session.execute(delete(WiRowPredecessor).where(WiRowPredecessor.worksheet_id == ws.id))
    for rid, pred in sorted(set(edges), key=lambda p: (str(p[0]), str(p[1]))):
        session.add(WiRowPredecessor(worksheet_id=ws.id, wi_row_id=rid, pred_wi_row_id=pred))
    ws.precedence_mode = MODE_EXPLICIT
    await session.flush()


async def replace_precedence(
    session: AsyncSession, worksheet_id: uuid.UUID, payload: PrecedencePut, *, actor: str,
) -> PrecedenceOut:
    """整份取代（PUT）。順序：存在 → 草稿 → revision CAS（409，取鎖）→ 鎖後再確認草稿 → 檢查（422）→ 寫入 → 稽核與處理紀錄 → 收尾。

    先 CAS 再驗圖：驗圖要讀 row／level，要在拿到工時表列鎖之後讀，才不會驗到別人正要改掉的資料。
    驗圖失敗丟例外，整個 transaction 由 `get_db_session` 回滾，revision 不會被 bump 走。"""
    from ddm_v2.services.v2 import worksheet_service as ws_svc

    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise ws_svc.WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    if pv is None or pv.status != "draft":  # fail-closed：找不到版本也不放行
        raise ws_svc.NotEditable(f"版本狀態為 {pv.status if pv else '不存在'}，已凍結不可存（請另存新檔）")

    await bump_worksheet_revision(
        session, worksheet_id=worksheet_id, base_revision=payload.expected_revision_no, edited_by=actor)
    await ws_svc.assert_version_still_draft(session, ws.process_version_id)

    row_ids = set((await session.execute(select(WiRow.id).where(WiRow.worksheet_id == worksheet_id))).scalars().all())
    validate_graph(row_ids, payload.edges, payload.groups, payload.atomics)

    from_mode = ws.precedence_mode
    edge_set = {(e.wi_row_id, e.pred_wi_row_id) for e in payload.edges}
    before = await ws_svc.row_views(session, worksheet_id)
    await write_explicit(
        session, ws, edges=edge_set,
        groups=[(g.key, g.members) for g in payload.groups],
        atomics=[(a.key, a.members) for a in payload.atomics],
    )
    after = await ws_svc.row_views(session, worksheet_id)
    for rid, (_content, level) in after.items():
        changes = rr.diff(before[rid][1], level) if rid in before else {}
        if changes:
            await rr.record(session, row_id=rid, worksheet_id=worksheet_id, stage="level", outcome="done",
                            actor=actor, changes=changes, detail={"fields": sorted(changes), "via": "precedence"})
    await log_audit(
        session, entity_type="process_version", entity_id=ws.process_version_id, action="precedence_replace",
        from_status=pv.status, to_status=pv.status, actor=actor,
        payload={"worksheet_id": str(worksheet_id), "from_mode": from_mode, "edges": len(edge_set),
                 "groups": len(payload.groups), "atomics": len(payload.atomics)},
    )
    await ws_svc.finalize_content_change(session, ws, edited_by=actor)
    return await read_precedence(session, worksheet_id)


async def save_layout(
    session: AsyncSession, worksheet_id: uuid.UUID, payload: PrecedenceLayoutPut, *, actor: str,
) -> PrecedenceLayout:
    """只存畫面位置：不 bump revision、不進 content_hash。草稿限定。"""
    from ddm_v2.services.v2 import worksheet_service as ws_svc

    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise ws_svc.WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    if pv is None or pv.status != "draft":  # fail-closed
        raise ws_svc.NotEditable(f"版本狀態為 {pv.status if pv else '不存在'}，已凍結不可存（請另存新檔）")
    ws.precedence_layout = payload.layout.model_dump(mode="json")
    await session.flush()
    # 位置每拖一下就存一次；每次都寫審計會膨脹。距上次紀錄超過間隔才寫一筆，只登記「大致何時有整理位置」。
    last = (await session.execute(
        select(func.max(WorkflowAuditLog.created_at)).where(
            WorkflowAuditLog.entity_type == "process_version",
            WorkflowAuditLog.entity_id == ws.process_version_id,
            WorkflowAuditLog.action == "precedence_layout_save",
        )
    )).scalar_one_or_none()
    if last is None or datetime.now(timezone.utc) - last.astimezone(timezone.utc) > LAYOUT_AUDIT_INTERVAL:
        await log_audit(
            session, entity_type="process_version", entity_id=ws.process_version_id, action="precedence_layout_save",
            from_status=pv.status, to_status=pv.status, actor=actor,
            payload={"worksheet_id": str(worksheet_id), "cards": len(payload.layout.cards)},
        )
    return payload.layout
