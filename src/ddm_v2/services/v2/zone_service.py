"""物件歸區（ADR-038 D5.2 步驟 3；ADR-041 §3.5 修訂：按設置版本記）。

區域本身來自 DSX 的設置版本（`layout_service`，不可變）；這裡只管「哪個物件歸在哪個區域」。歸區是 MOST 使用者資料，
按工時表釘住的設置版本記，可編輯。物件是 `work_vocab_items`。

權限只用既有四級角色（BL-ENG-19）：讀 viewer、寫 analyst。

類別與區域類型（ADR-043 D1）：零件只能歸拿料區、工具只能歸工具區、地點任何區、手不歸區。只檢查**這次有變動**的項目；
既有不符的歸區（v2_0063 搬移留下的）不擋存檔，畫面標「需重新歸區」。
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.worksheet import MostWorksheet, WiRow
from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone, ZoneCategory
from ddm_v2.services.v2 import layout_service as ls
from ddm_v2.services.v2 import vocab_kinds as vk
from ddm_v2.services.v2.layout_service import SkuNotFound  # noqa: F401  re-export（路由使用）


class ZoneNotInLayout(Exception):
    """區域不屬於這份工時表釘住的設置版本（或不存在）。"""

    def __init__(self, ids: Sequence[uuid.UUID]) -> None:
        super().__init__(", ".join(sorted(str(i) for i in ids)))
        self.ids = list(ids)


class ZoneKindMismatch(Exception):
    """物件的類別不能歸到這種區域（ADR-043 D1）。items：[(vocab_id, kind, zone_type)]。"""

    def __init__(self, items: Sequence[tuple[uuid.UUID, str, str]]) -> None:
        super().__init__(", ".join(f"{v}:{k}->{z}" for v, k, z in items))
        self.items = list(items)


class FixtureZoneInvalid(Exception):
    """預設治具不是這份工時表釘住設置版本裡的治具區。"""


class NoLayout(Exception):
    """這個 SKU 還沒有任何工作站設置（沒有可歸的區域）。"""


class VocabNotFound(Exception):
    def __init__(self, ids: Sequence[uuid.UUID]) -> None:
        super().__init__(", ".join(sorted(str(i) for i in ids)))
        self.ids = list(ids)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def list_object_zones(session: AsyncSession, layout_version_id: uuid.UUID) -> list[SkuObjectZone]:
    return list((await session.execute(
        select(SkuObjectZone).where(SkuObjectZone.layout_version_id == layout_version_id)
        .order_by(SkuObjectZone.assigned_at)
    )).scalars())


async def worksheet_object_zones(session: AsyncSession, worksheet_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID | None, list[SkuObjectZone]]:
    """(sku_id, 釘住的版本, 歸區)。SKU 還沒有設置時版本為 None、歸區為空。"""
    sku_id, vid = await ls.pinned_for(session, worksheet_id)
    return sku_id, vid, (await list_object_zones(session, vid) if vid else [])


async def set_worksheet_object_zones(
    session: AsyncSession, worksheet_id: uuid.UUID, items: Sequence[tuple[uuid.UUID, uuid.UUID | None]], *, actor: str,
) -> tuple[uuid.UUID, uuid.UUID, list[SkuObjectZone]]:
    """一次設定多個物件的區域（zone_id=None＝取消歸區），記在這份工時表釘住的版本。同一請求內同一物件以最後一筆為準。"""
    # 鎖順序：先工時表、再 SKU（與改用新版相同，不會互等）。歸區記在釘住的設置版本上（ADR-047 D1：版本屬於一個工時表版本，複本各自獨立），
    # 只有草稿版本能改（和改用新版一致）；凍結的版本只能讀
    ws, pv = await ls.worksheet_context(session, worksheet_id, lock=True)
    if pv.status != "draft":
        raise ls.NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")
    await ls.require_sku(session, pv.sku_id, lock=True)  # 與擷取、其他歸區依序執行
    vid = await ls.ensure_pinned(session, ws, pv)
    if vid is None:
        raise NoLayout(str(pv.sku_id))
    return pv.sku_id, vid, await set_object_zones(session, pv.sku_id, vid, items, actor=actor)


async def set_default_fixture(session: AsyncSession, worksheet_id: uuid.UUID, zone_id: uuid.UUID | None, *,
                              actor: str) -> MostWorksheet:
    """指定（或清掉）工時表的預設治具（ADR-043 D2）：釘住的版本有多個治具區時，零件在產品上的座標用它。只有草稿版本能改。
    改了之後草稿的計算指紋會變（端點的區域變了），確認時自動重算。"""
    ws, pv = await ls.worksheet_context(session, worksheet_id, lock=True)
    if pv.status != "draft":
        raise ls.NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")
    vid = await ls.ensure_pinned(session, ws, pv)
    if vid is None:
        raise NoLayout(str(pv.sku_id))
    if zone_id is not None:
        ok = (await session.execute(
            select(SkuZone.id).join(ZoneCategory, ZoneCategory.id == SkuZone.category_id)
            .where(SkuZone.id == zone_id, SkuZone.layout_version_id == vid, ZoneCategory.code == "fixture")
        )).scalar_one_or_none()
        if ok is None:
            raise FixtureZoneInvalid(str(zone_id))
    if ws.default_fixture_zone_id != zone_id:
        from ddm_v2.models.v2.distance import WiRowDistanceSuggestion
        from ddm_v2.services.v2.audit_service import log_audit

        before = ws.default_fixture_zone_id
        ws.default_fixture_zone_id = zone_id
        # 已存的距離建議是用舊治具算的：刪掉（同改用新版設置），要重算
        await session.execute(delete(WiRowDistanceSuggestion).where(WiRowDistanceSuggestion.worksheet_id == ws.id))
        # 工時表與工序版本 1:1；稽核表的實體類型沿用 process_version
        await log_audit(session, entity_type="process_version", entity_id=pv.id, action="default_fixture_set",
                        from_status=None, to_status=None, actor=actor,
                        payload={"worksheet_id": str(ws.id), "from": str(before) if before else None,
                                 "to": str(zone_id) if zone_id else None})
    await session.flush()
    return ws


async def set_object_zones(
    session: AsyncSession, sku_id: uuid.UUID, layout_version_id: uuid.UUID,
    items: Sequence[tuple[uuid.UUID, uuid.UUID | None]], *, actor: str,
) -> list[SkuObjectZone]:
    wanted: dict[uuid.UUID, uuid.UUID | None] = {}
    for vocab_id, zone_id in items:
        wanted[vocab_id] = zone_id
    # 只擋「要歸區」的物件是否存在且未刪除；取消歸區不檢查（已刪除的物件也要能取消）
    to_assign = [v for v, z in wanted.items() if z is not None]
    found = dict((await session.execute(
        select(WorkVocabItem.id, WorkVocabItem.kind).where(
            WorkVocabItem.id.in_(to_assign), WorkVocabItem.deleted_at.is_(None), WorkVocabItem.is_active.is_(True),
            # ADR-040 D2：候選物件只能歸到它所屬 SKU 的區域（別的 SKU 的候選當作不存在）
            (WorkVocabItem.status == "active") | (WorkVocabItem.candidate_sku_id == sku_id),
        )
    )).all()) if to_assign else {}
    if missing := [v for v in to_assign if v not in found]:
        raise VocabNotFound(missing)
    zone_ids = {z for z in wanted.values() if z is not None}
    zone_types: dict[uuid.UUID, str] = {}
    if zone_ids:
        zone_types = dict((await session.execute(
            select(SkuZone.id, ZoneCategory.code).join(ZoneCategory, ZoneCategory.id == SkuZone.category_id)
            .where(SkuZone.id.in_(list(zone_ids)), SkuZone.layout_version_id == layout_version_id)
        )).all())
        if bad := sorted(zone_ids - set(zone_types), key=str):
            raise ZoneNotInLayout(bad)
    existing = {
        r.vocab_item_id: r
        for r in (await session.execute(
            select(SkuObjectZone).where(SkuObjectZone.layout_version_id == layout_version_id,
                                        SkuObjectZone.vocab_item_id.in_(list(wanted))).with_for_update()
        )).scalars()
    }
    # 只檢查有變動的項目：沒動的既有歸區即使類別不符也不擋（不讓舊資料卡住整份存檔）
    mismatch = [(v, found[v], zone_types[z]) for v, z in wanted.items()
                if z is not None and (existing.get(v) is None or existing[v].zone_id != z)
                and not vk.zone_allowed(found[v], zone_types[z])]
    if mismatch:
        raise ZoneKindMismatch(mismatch)
    now = _now()
    for vocab_id, zone_id in wanted.items():
        row = existing.get(vocab_id)
        if zone_id is None:
            if row is not None:
                await session.delete(row)
            continue
        if row is None:
            session.add(SkuObjectZone(layout_version_id=layout_version_id, vocab_item_id=vocab_id, zone_id=zone_id,
                                      assigned_by=actor, assigned_at=now))
        elif row.zone_id != zone_id:
            row.zone_id = zone_id
            row.assigned_by = actor
            row.assigned_at = now
    await session.flush()
    return await list_object_zones(session, layout_version_id)


_ROLE_COLUMNS = (
    ("object", WiRow.object_vocab_id),
    ("from", WiRow.from_vocab_id),
    ("to", WiRow.to_vocab_id),
    ("tool", WiRow.tool_vocab_id),
)


async def worksheet_objects(
    session: AsyncSession, worksheet_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID | None, list[dict[str, Any]]]:
    """這份工時表用到的物件去重列出，附目前的歸區（D5.2 步驟 3；歸區取自釘住的設置版本）。"""
    try:
        sku_id, vid = await ls.pinned_for(session, worksheet_id)
    except ls.WorksheetNotFound:
        raise SkuNotFound(f"worksheet {worksheet_id}") from None
    rows = (await session.execute(
        select(WiRow.id, WiRow.object_vocab_id, WiRow.from_vocab_id, WiRow.to_vocab_id, WiRow.tool_vocab_id)
        .where(WiRow.worksheet_id == worksheet_id)
        .where(or_(*(c.is_not(None) for _, c in _ROLE_COLUMNS)))
    )).all()
    roles: dict[uuid.UUID, set[str]] = {}
    row_ids: dict[uuid.UUID, set[uuid.UUID]] = {}
    for r in rows:
        for role, v in (("object", r.object_vocab_id), ("from", r.from_vocab_id), ("to", r.to_vocab_id),
                        ("tool", r.tool_vocab_id)):
            if v is not None:
                roles.setdefault(v, set()).add(role)
                row_ids.setdefault(v, set()).add(r.id)
    if not roles:
        return sku_id, vid, []
    items = {v.id: v for v in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(list(roles)))
    )).scalars()}
    assigned = {a.vocab_item_id: a.zone_id for a in (await session.execute(
        select(SkuObjectZone).where(SkuObjectZone.layout_version_id == vid,
                                    SkuObjectZone.vocab_item_id.in_(list(roles)))
    )).scalars()} if vid else {}
    order = {"object": 0, "from": 1, "to": 2, "tool": 3}
    out = []
    for v, rs in roles.items():
        item = items.get(v)
        if item is None:
            continue
        out.append({
            "vocab_item_id": v, "kind": item.kind, "name_zh": item.name_zh, "name_en": item.name_en,
            "roles": sorted(rs, key=order.__getitem__), "row_count": len(row_ids[v]), "zone_id": assigned.get(v),
        })
    out.sort(key=lambda o: (o["zone_id"] is not None, o["name_zh"]))
    return sku_id, vid, out
