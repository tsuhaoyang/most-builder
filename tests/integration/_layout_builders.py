"""整合測試共用：直接在 DB 建 SKU 設置版本、區域、歸區（正式路徑是 DSX 回報＋「擷取目前設置」；見 test_layouts.py）。"""
from __future__ import annotations

import hashlib
import json
import uuid
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm.attributes import set_committed_value

from ddm_v2.models.v2.layout import SkuLayoutVersion
from ddm_v2.models.v2.worksheet import MostWorksheet
from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone, ZoneCategory


async def make_layout(
    db_session, sku_id, zones: list[tuple[str, str, tuple[float, float, float]]], *,
    operator: tuple[float, float, float] | None = None, base_version_id=None, commit: bool = True,
    worksheet_id=None, pin: bool = True,
) -> tuple[SkuLayoutVersion, dict[str, SkuZone]]:
    """zones＝[(DSX 區域編號, 類型, (x, y, z))]。回傳 (版本, {編號: 區域})。版本號接在該 SKU 目前最大值之後。

    `worksheet_id`：版本掛在這份工時表的工時表版本上（`pin=True` 時並釘給它）（ADR-047：不再自動釘 SKU 最新版）。沒給＝孤兒版本
    （`process_version_id` NULL，哪份工時表都找不到）。"""
    n = (await db_session.execute(
        select(func.coalesce(func.max(SkuLayoutVersion.version_no), 0)).where(SkuLayoutVersion.sku_id == sku_id)
    )).scalar_one()
    scene = {"test_scene": n + 1, "zones": [z[0] for z in zones]}
    raw = json.dumps(scene, sort_keys=True, separators=(",", ":"))
    v = SkuLayoutVersion(
        id=uuid.uuid4(), sku_id=sku_id, version_no=n + 1, base_version_id=base_version_id,
        operator=({"code": "OP-1", "x": operator[0], "y": operator[1], "z": operator[2]} if operator else None),
        scene=scene, scene_hash=hashlib.sha256(raw.encode()).hexdigest(), scene_bytes=len(raw), zone_count=len(zones),
        created_by="t")
    db_session.add(v)
    await db_session.flush()
    if worksheet_id is not None:
        await pin_layout(db_session, worksheet_id, v.id, pin=pin)
    cats = {c.code: c.id for c in (await db_session.execute(select(ZoneCategory))).scalars()}
    out: dict[str, SkuZone] = {}
    for code, typ, (x, y, z) in zones:
        row = SkuZone(id=uuid.uuid4(), layout_version_id=v.id, category_id=cats[typ], name=code, dsx_zone_code=code,
                      center_x=Decimal(str(x)), center_y=Decimal(str(y)), center_z=Decimal(str(z)))
        db_session.add(row)
        out[code] = row
    await db_session.flush()
    if commit:
        await db_session.commit()
    return v, out


def assign(db_session, layout_version_id, vocab_item_id, zone_id, *, by: str = "t") -> None:
    db_session.add(SkuObjectZone(layout_version_id=layout_version_id, vocab_item_id=vocab_item_id, zone_id=zone_id,
                                 assigned_by=by))


async def pin_layout(db_session, worksheet_id, layout_id, *, commit: bool = False, pin: bool = True) -> None:
    """把設置版本掛到該工時表的工時表版本（NULL→值，trigger 只放行這一次）並（`pin=True`）釘給它（測試用：直接造資料，不經擷取）。"""
    layout_id = uuid.UUID(str(layout_id))
    pv_id = (await db_session.execute(
        select(MostWorksheet.process_version_id).where(MostWorksheet.id == worksheet_id))).scalar_one()
    await db_session.execute(update(SkuLayoutVersion).where(SkuLayoutVersion.id == layout_id)
                             .values(process_version_id=pv_id))
    if pin:
        await db_session.execute(update(MostWorksheet).where(MostWorksheet.id == worksheet_id)
                                 .values(layout_version_id=layout_id))
    # 已用 Core UPDATE 寫入；同步 identity map，別讓 ORM 再 UPDATE 一次（trigger 只放行 NULL→值）
    set_committed_value(await db_session.get(SkuLayoutVersion, layout_id), "process_version_id", pv_id)
    if commit:
        await db_session.commit()
