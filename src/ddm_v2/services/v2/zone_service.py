"""區域、DSX 同步、物件歸區（ADR-038 D5.1–D5.5，W7a；ADR-041 §3.5）。

- 區域按 SKU 保存（D5.1），**只由 `sync_from_dsx` 建立與更新**（ADR-041 §3.5）：使用者按「同步」→ 拉 DSX
  `GET /api/v1/placements` → 存一份快照 → 依 DSX 的區域（DSX 編號、名稱、類型、中心座標）新增或更新 `sku_zones`。
  不提供手動新增、改名、改類型。沒按同步，3D 裡的拖動不會改變任何已存的座標（I6）。
- DSX 少了某個區域：沒有物件歸在它底下就刪掉；還有就留著、標「DSX 已無」、清掉中心座標，提示人重新歸區。
- 快照另存作業員身體中心座標；算距離時「人」的位置優先用它（沒有才用建模政策的人端偏移）。
- 物件歸區：(SKU, 物件) → 區域，按 SKU 記住（D5.2 步驟 3）；物件是 `work_vocab_items`。
- DSX 沒有認證，回應當不可信輸入（`dsx_client` 有筆數與字串上限、拒絕非有限數與未知的區域類型）。

權限只用既有四級角色（BL-ENG-19）：讀 viewer、寫 analyst。
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ddm_v2.models.v2.org import Sku
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
from ddm_v2.models.v2.zone import SkuObjectZone, SkuPlacementSnapshot, SkuZone, ZoneCategory
from ddm_v2.schemas.v2.zone import MAX_ZONES_PER_SKU
from ddm_v2.services.v2 import dsx_client
from ddm_v2.settings import get_settings


class SkuNotFound(Exception):
    pass


class ZoneNotFound(Exception):
    pass


class ZoneNotInDsx(Exception):
    """要把物件歸進「DSX 已無」的區域（沒有中心座標，算不出距離）。已經歸在那裡的不受影響。"""

    def __init__(self, ids: Sequence[uuid.UUID]) -> None:
        super().__init__(", ".join(sorted(str(i) for i in ids)))
        self.ids = list(ids)


class TooManyZones(Exception):
    pass


class VocabNotFound(Exception):
    def __init__(self, ids: Sequence[uuid.UUID]) -> None:
        super().__init__(", ".join(sorted(str(i) for i in ids)))
        self.ids = list(ids)


class DsxDisabled(Exception):
    """DSX 整合開關關著（`DDM_DSX_INTEGRATION_ENABLED`）。"""


class DsxMisconfigured(Exception):
    """DSX 整合開著但設定不完整（沒有 base URL）。"""


@dataclass
class SyncChanges:
    added: list[uuid.UUID] = field(default_factory=list)
    # DSX 已無、但還有物件歸在底下而留著的區域
    missing: list[uuid.UUID] = field(default_factory=list)
    # DSX 已無、沒有物件而刪掉的區域數
    removed: int = 0


# 每個 SKU 保留最近幾份座標快照（區域只引用最新一份；舊的留著查歷史，太舊的刪掉）
KEEP_SNAPSHOTS_PER_SKU = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def point_of(x: Decimal | None, y: Decimal | None, z: Decimal | None) -> dict[str, float] | None:
    if x is None or y is None or z is None:
        return None
    return {"x": float(x), "y": float(y), "z": float(z)}


def zone_out(z: SkuZone) -> dict[str, Any]:
    return {
        "id": z.id, "sku_id": z.sku_id, "category_id": z.category_id, "name": z.name,
        "dsx_zone_code": z.dsx_zone_code, "dsx_missing": z.dsx_missing_at is not None,
        "center": point_of(z.center_x, z.center_y, z.center_z),
        "center_snapshot_id": z.center_snapshot_id, "updated_at": z.updated_at,
    }


def snapshot_out(s: SkuPlacementSnapshot) -> dict[str, Any]:
    return {
        "id": s.id, "sku_id": s.sku_id, "dsx_station_id": s.dsx_station_id,
        "placement_revision": s.placement_revision, "synced_by": s.synced_by, "synced_at": s.synced_at,
        "placement_count": s.placement_count, "operator": operator_point(s),
    }


def operator_point(s: SkuPlacementSnapshot | None) -> dict[str, Any] | None:
    """快照裡的作業員身體中心（DSX 沒給為 None）。`latest_snapshot` 會延後載入 placements，但 operator 照常載入。"""
    op = s.operator if s is not None else None
    if not op:
        return None
    return {"code": op["code"], "x": float(op["x"]), "y": float(op["y"]), "z": float(op["z"])}


# ── 類別 ────────────────────────────────────────────────────────────────────

async def list_categories(session: AsyncSession) -> list[ZoneCategory]:
    return list((await session.execute(select(ZoneCategory).order_by(ZoneCategory.sort_order, ZoneCategory.code))).scalars())


# ── 區域 ────────────────────────────────────────────────────────────────────

async def _require_sku(session: AsyncSession, sku_id: uuid.UUID, *, lock: bool = False) -> Sku:
    stmt = select(Sku).where(Sku.id == sku_id)
    if lock:
        # 同一 SKU 的區域新增、同步、歸區依序執行（上限與名稱唯一不會被並行繞過）
        stmt = stmt.with_for_update()
    sku = (await session.execute(stmt)).scalar_one_or_none()
    if sku is None:
        raise SkuNotFound(str(sku_id))
    return sku


async def list_zones(session: AsyncSession, sku_id: uuid.UUID) -> tuple[list[SkuZone], SkuPlacementSnapshot | None]:
    await _require_sku(session, sku_id)
    zones = list((await session.execute(
        select(SkuZone).where(SkuZone.sku_id == sku_id).order_by(SkuZone.dsx_zone_code))).scalars())
    return zones, await latest_snapshot(session, sku_id)


async def latest_snapshot(session: AsyncSession, sku_id: uuid.UUID) -> SkuPlacementSnapshot | None:
    """最近一次同步（不載入 placements 本體）。"""
    return (
        await session.execute(
            select(SkuPlacementSnapshot)
            .options(defer(SkuPlacementSnapshot.placements), defer(SkuPlacementSnapshot.zones))
            .where(SkuPlacementSnapshot.sku_id == sku_id)
            .order_by(SkuPlacementSnapshot.synced_at.desc(), SkuPlacementSnapshot.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


# ── DSX ─────────────────────────────────────────────────────────────────────

def _dsx_settings() -> tuple[str, float]:
    s = get_settings()
    if not s.dsx_integration_enabled:
        raise DsxDisabled("DSX 整合未開啟")
    if not s.dsx_api_base_url:
        raise DsxMisconfigured("DDM_DSX_INTEGRATION_ENABLED=1 但 DDM_DSX_API_BASE_URL 未設定")
    return s.dsx_api_base_url, s.dsx_timeout_s


async def sync_from_dsx(
    session: AsyncSession, sku_id: uuid.UUID, *, actor: str
) -> tuple[SkuPlacementSnapshot, SkuPlacementSnapshot | None, list[SkuZone], SyncChanges]:
    """拉 DSX、存快照、依 DSX 的區域新增／更新／刪除 `sku_zones`（ADR-041 §3.5）。

    回傳 (新快照, 前一份快照, 同步後的區域, 變動)。前一份讓畫面提示「DSX 站別或版本和上次不同」
    （DSX 共用一個場景，同步進哪個 SKU 靠使用者，D5.4）。

    呼叫端的 session 在這之前不能有未提交的寫入：呼叫 DSX 前會結束目前交易，等外部服務期間不占 DB 連線。
    """
    base_url, timeout_s = _dsx_settings()
    await _require_sku(session, sku_id)
    if session.new or session.dirty or session.deleted:
        raise RuntimeError("sync_from_dsx requires a session without pending writes")
    await session.commit()
    data = await dsx_client.get_placements(base_url=base_url, timeout_s=timeout_s)
    await _require_sku(session, sku_id, lock=True)
    existing = {z.dsx_zone_code: z for z in (await session.execute(
        select(SkuZone).where(SkuZone.sku_id == sku_id).with_for_update()
    )).scalars()}
    dsx_codes = {z.code for z in data.zones}
    gone = [z for c, z in existing.items() if c not in dsx_codes]
    in_use = set((await session.execute(
        select(SkuObjectZone.zone_id).where(SkuObjectZone.zone_id.in_([z.id for z in gone]))
    )).scalars()) if gone else set()
    # 上限算同步後的總數：DSX 這次的區域＋DSX 已無但還有物件而留著的
    total = len(data.zones) + len(in_use)
    if total > MAX_ZONES_PER_SKU:
        raise TooManyZones(f"同步後會有 {total} 個區域，每個 SKU 最多 {MAX_ZONES_PER_SKU} 個")
    previous = await latest_snapshot(session, sku_id)
    now = _now()
    op = data.operator
    snap = SkuPlacementSnapshot(
        id=uuid.uuid4(), sku_id=sku_id, dsx_station_id=data.station_id, placement_revision=data.placement_revision,
        placements=[{"object_id": p.object_id, "x": p.x, "y": p.y, "z": p.z, "point_source": p.point_source}
                    for p in data.placements],
        zones=[{"code": z.code, "name": z.name, "type": z.type, "x": z.x, "y": z.y, "z": z.z} for z in data.zones],
        operator={"code": op.code, "x": op.x, "y": op.y, "z": op.z} if op else None,
        placement_count=len(data.placements), synced_by=actor, synced_at=now,
    )
    session.add(snap)
    await session.flush()
    cats = {c.code: c.id for c in (await session.execute(select(ZoneCategory))).scalars()}
    changes = SyncChanges()
    for dz in data.zones:
        z = existing.pop(dz.code, None)
        if z is None:
            z = SkuZone(id=uuid.uuid4(), sku_id=sku_id, dsx_zone_code=dz.code, created_by=actor, created_at=now)
            session.add(z)
            changes.added.append(z.id)
        z.name = dz.name
        z.category_id = cats[dz.type]
        z.center_x, z.center_y, z.center_z = (Decimal(str(round(v, 2))) for v in (dz.x, dz.y, dz.z))
        z.center_snapshot_id = snap.id
        z.dsx_missing_at = None
        z.updated_by = actor
        z.updated_at = now
    # DSX 已無的區域：沒有物件歸在它底下就刪；有就留著標「DSX 已無」，不沿用舊座標（現在不知道它在哪）。
    # 拿著 SKU 鎖判斷：歸區也要先鎖 SKU，所以判斷之後不會有人插進來
    if existing:
        for z in existing.values():
            if z.id in in_use:
                if z.dsx_missing_at is None:
                    z.dsx_missing_at = now
                z.center_x = z.center_y = z.center_z = None
                z.center_snapshot_id = None
                z.updated_by = actor
                z.updated_at = now
                changes.missing.append(z.id)
            else:
                await session.delete(z)
                changes.removed += 1
    await session.flush()
    await _prune_snapshots(session, sku_id)
    zones = list((await session.execute(
        select(SkuZone).where(SkuZone.sku_id == sku_id).order_by(SkuZone.dsx_zone_code)
    )).scalars())
    return snap, previous, zones, changes


async def _prune_snapshots(session: AsyncSession, sku_id: uuid.UUID) -> None:
    """每個 SKU 只留最近 `KEEP_SNAPSHOTS_PER_SKU` 份；區域引用的快照（最新一份）一定在保留範圍內。"""
    keep = select(SkuPlacementSnapshot.id).where(SkuPlacementSnapshot.sku_id == sku_id).order_by(
        SkuPlacementSnapshot.synced_at.desc(), SkuPlacementSnapshot.id.desc()
    ).limit(KEEP_SNAPSHOTS_PER_SKU)
    await session.execute(
        delete(SkuPlacementSnapshot).where(
            SkuPlacementSnapshot.sku_id == sku_id, SkuPlacementSnapshot.id.not_in(keep.scalar_subquery())
        )
    )
    await session.flush()


# ── 物件歸區 ────────────────────────────────────────────────────────────────

async def list_object_zones(session: AsyncSession, sku_id: uuid.UUID) -> list[SkuObjectZone]:
    await _require_sku(session, sku_id)
    return list((await session.execute(
        select(SkuObjectZone).where(SkuObjectZone.sku_id == sku_id).order_by(SkuObjectZone.assigned_at)
    )).scalars())


async def set_object_zones(
    session: AsyncSession, sku_id: uuid.UUID, items: Sequence[tuple[uuid.UUID, uuid.UUID | None]], *, actor: str
) -> list[SkuObjectZone]:
    """一次設定多個物件的區域（zone_id=None＝取消歸區）。同一請求內同一物件以最後一筆為準。"""
    await _require_sku(session, sku_id, lock=True)
    wanted: dict[uuid.UUID, uuid.UUID | None] = {}
    for vocab_id, zone_id in items:
        wanted[vocab_id] = zone_id
    # 只擋「要歸區」的物件是否存在且未刪除；取消歸區不檢查（已刪除的物件也要能取消）
    to_assign = [v for v, z in wanted.items() if z is not None]
    found = set((await session.execute(
        select(WorkVocabItem.id).where(
            WorkVocabItem.id.in_(to_assign), WorkVocabItem.deleted_at.is_(None), WorkVocabItem.is_active.is_(True),
            # ADR-040 D2：候選物件只能歸到它所屬 SKU 的區域（別的 SKU 的候選當作不存在）
            (WorkVocabItem.status == "active") | (WorkVocabItem.candidate_sku_id == sku_id),
        )
    )).scalars()) if to_assign else set()
    if missing := [v for v in to_assign if v not in found]:
        raise VocabNotFound(missing)
    zone_ids = {z for z in wanted.values() if z is not None}
    missing_zones: set[uuid.UUID] = set()
    if zone_ids:
        found_zones = (await session.execute(
            select(SkuZone.id, SkuZone.dsx_missing_at).where(SkuZone.id.in_(list(zone_ids)), SkuZone.sku_id == sku_id)
        )).all()
        if bad := sorted(zone_ids - {z for z, _ in found_zones}, key=str):
            raise ZoneNotFound(", ".join(str(b) for b in bad))
        missing_zones = {z for z, m in found_zones if m is not None}
    existing = {
        r.vocab_item_id: r
        for r in (await session.execute(
            select(SkuObjectZone).where(SkuObjectZone.sku_id == sku_id, SkuObjectZone.vocab_item_id.in_(list(wanted)))
            .with_for_update()
        )).scalars()
    }
    # ADR-041 §3.5：不能新歸進 DSX 已無的區域；已經在那裡的（整批重送現值）放行
    if into_missing := [v for v, z in wanted.items()
                        if z in missing_zones and (existing.get(v) is None or existing[v].zone_id != z)]:
        raise ZoneNotInDsx(into_missing)
    now = _now()
    for vocab_id, zone_id in wanted.items():
        row = existing.get(vocab_id)
        if zone_id is None:
            if row is not None:
                await session.delete(row)
            continue
        if row is None:
            session.add(SkuObjectZone(sku_id=sku_id, vocab_item_id=vocab_id, zone_id=zone_id,
                                      assigned_by=actor, assigned_at=now))
        elif row.zone_id != zone_id:
            row.zone_id = zone_id
            row.assigned_by = actor
            row.assigned_at = now
    await session.flush()
    return await list_object_zones(session, sku_id)


async def worksheet_sku_id(session: AsyncSession, worksheet_id: uuid.UUID) -> uuid.UUID | None:
    return (await session.execute(
        select(ProcessVersion.sku_id)
        .join(MostWorksheet, MostWorksheet.process_version_id == ProcessVersion.id)
        .where(MostWorksheet.id == worksheet_id)
    )).scalar_one_or_none()


_ROLE_COLUMNS = (
    ("object", WiRow.object_vocab_id),
    ("from", WiRow.from_vocab_id),
    ("to", WiRow.to_vocab_id),
    ("tool", WiRow.tool_vocab_id),
)


async def worksheet_objects(session: AsyncSession, worksheet_id: uuid.UUID) -> tuple[uuid.UUID, list[dict[str, Any]]]:
    """這份工時表用到的物件去重列出，附目前的歸區（D5.2 步驟 3）。"""
    sku_id = await worksheet_sku_id(session, worksheet_id)
    if sku_id is None:
        raise SkuNotFound(f"worksheet {worksheet_id}")
    rows = (await session.execute(
        select(WiRow.id, WiRow.object_vocab_id, WiRow.from_vocab_id, WiRow.to_vocab_id, WiRow.tool_vocab_id)
        .where(WiRow.worksheet_id == worksheet_id)
        .where(or_(*(c.is_not(None) for _, c in _ROLE_COLUMNS)))
    )).all()
    roles: dict[uuid.UUID, set[str]] = {}
    row_ids: dict[uuid.UUID, set[uuid.UUID]] = {}
    for r in rows:
        for role, vid in (("object", r.object_vocab_id), ("from", r.from_vocab_id), ("to", r.to_vocab_id),
                          ("tool", r.tool_vocab_id)):
            if vid is not None:
                roles.setdefault(vid, set()).add(role)
                row_ids.setdefault(vid, set()).add(r.id)
    if not roles:
        return sku_id, []
    items = {v.id: v for v in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(list(roles)))
    )).scalars()}
    assigned = {a.vocab_item_id: a.zone_id for a in (await session.execute(
        select(SkuObjectZone).where(SkuObjectZone.sku_id == sku_id, SkuObjectZone.vocab_item_id.in_(list(roles)))
    )).scalars()}
    order = {"object": 0, "from": 1, "to": 2, "tool": 3}
    out = []
    for vid, rs in roles.items():
        v = items.get(vid)
        if v is None:
            continue
        out.append({
            "vocab_item_id": vid, "kind": v.kind, "name_zh": v.name_zh, "name_en": v.name_en,
            "roles": sorted(rs, key=order.__getitem__), "row_count": len(row_ids[vid]), "zone_id": assigned.get(vid),
        })
    out.sort(key=lambda o: (o["zone_id"] is not None, o["name_zh"]))
    return sku_id, out
