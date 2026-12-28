"""另存新版 A／B（ADR-047 D3、Q1、Q8，實作計畫步驟 4）：`POST /worksheets/{id}/clone` 的 `layout_mode`。

鎖住的事：
- carry（沒帶時也是）：設置複製成新工時表版本自己的一份（version_no=1、base_version_id＝來源；區域、作業員、scene、歸區、
  預設治具依區域編號帶過去）；改複本不影響來源；直接算距離結果與來源一致；擁有者是另存的人；凍結的來源也能另存。
- fresh：不釘版、沒有歸區與預設治具；列的距離狀態只清 confirmed，人填的（manual、not_applicable）保留。
- 來源沒有設置：carry 等同 fresh。
"""
from __future__ import annotations

import uuid

import pytest
from _layout_builders import make_layout
from sqlalchemy import func, select, text
from test_distance_suggestions import Station

from ddm_v2.models.v2.layout import SkuLayoutVersion
from ddm_v2.models.v2.worksheet import MostCycle, MostWorksheet, ProcessVersion, WiRow
from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone
from ddm_v2.services.v2 import layout_service as layout

pytestmark = pytest.mark.integration


async def _station(db_session, *, status: str = "draft", attach: bool = True) -> Station:
    return await Station().build(db_session, status=status, operator=(0.0, 0.0, 110.0), attach=attach)


async def _rows(client, st: Station, statuses=("manual", "confirmed", "not_applicable")) -> list[dict]:
    rows = [st.gm(i + 1, frm=st.v_bin, to=st.v_fixture, distance_status=s) for i, s in enumerate(statuses)]
    r = await client.put(f"/api/v2/worksheets/{st.ws.id}", json={"rows": rows, "base_revision": 1})
    assert r.status_code == 200, r.text
    return rows


async def _freeze(db_session, st: Station, status: str = "approved") -> None:
    await db_session.execute(text("UPDATE process_versions SET status = :s WHERE id = :i"),
                             {"s": status, "i": st.ws.process_version_id})
    await db_session.commit()


async def _clone(client, ws_id, body=None):
    r = await client.post(f"/api/v2/worksheets/{ws_id}/clone", **({"json": body} if body is not None else {}))
    assert r.status_code in (200, 201), r.text
    return r.json()


async def _ws(db_session, ws_id) -> MostWorksheet:
    return (await db_session.execute(select(MostWorksheet).where(MostWorksheet.id == uuid.UUID(str(ws_id)))
                                     .execution_options(populate_existing=True))).scalar_one()


async def _zones(db_session, version_id) -> dict[str, SkuZone]:
    return {z.dsx_zone_code: z for z in (await db_session.execute(
        select(SkuZone).where(SkuZone.layout_version_id == version_id))).scalars()}


async def _assigned(db_session, version_id) -> dict:
    """{(物件, 區域編號)}：歸區筆數與內容（以區域編號比，區域 id 在複本裡不同）。"""
    rows = (await db_session.execute(
        select(SkuObjectZone.vocab_item_id, SkuZone.dsx_zone_code).join(SkuZone, SkuZone.id == SkuObjectZone.zone_id)
        .where(SkuObjectZone.layout_version_id == version_id))).all()
    return set(rows)


async def _statuses(db_session, ws_id) -> list[str | None]:
    return list((await db_session.execute(
        select(WiRow.distance_status).where(WiRow.worksheet_id == uuid.UUID(str(ws_id))).order_by(WiRow.seq_no))).scalars())


# ═════════ carry ═════════

async def test_carry_copies_the_layout_as_the_new_versions_own_and_defaults_to_it(client, db_session):
    st = await _station(db_session)
    r = await client.put(f"/api/v2/worksheets/{st.ws.id}/default-fixture", json={"zone_id": str(st.z_fixture.id)})
    assert r.status_code == 200, r.text
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id)  # 沒帶 body ＝ carry
    assert out["layout_mode"] == "carry"

    new_ws = await _ws(db_session, out["new_worksheet_id"])
    assert new_ws.layout_version_id is not None and new_ws.layout_version_id != st.layout.id
    copy = await db_session.get(SkuLayoutVersion, new_ws.layout_version_id)
    await db_session.refresh(st.layout)
    assert copy.process_version_id == new_ws.process_version_id != st.ws.process_version_id
    assert (copy.version_no, copy.base_version_id) == (1, st.layout.id)
    assert (copy.operator, copy.scene, copy.scene_hash, copy.zone_count, copy.sku_id) == (
        st.layout.operator, st.layout.scene, st.layout.scene_hash, st.layout.zone_count, st.layout.sku_id)

    src_zones, new_zones = await _zones(db_session, st.layout.id), await _zones(db_session, copy.id)
    assert set(src_zones) == set(new_zones) == {"bin", "fixture", "cart"}
    for code, z in src_zones.items():
        n = new_zones[code]
        assert n.id != z.id and (n.center_x, n.center_y, n.center_z, n.category_id) == (z.center_x, z.center_y, z.center_z, z.category_id)
    src_assign = await _assigned(db_session, st.layout.id)
    assert len(src_assign) == 4 and await _assigned(db_session, copy.id) == src_assign
    # 預設治具依區域編號帶到複本的區域
    assert new_ws.default_fixture_zone_id == new_zones["fixture"].id
    # 擁有者是另存的人（ADR-047 D4）
    new_pv = await db_session.get(ProcessVersion, new_ws.process_version_id)
    assert new_pv.owner_employee_no == new_pv.created_by and new_pv.owner_employee_no
    # 來源沒被動到
    assert (await _ws(db_session, st.ws.id)).layout_version_id == st.layout.id


async def test_editing_the_copy_does_not_touch_the_source(client, db_session):
    st = await _station(db_session)
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id, {"layout_mode": "carry"})
    new_id = out["new_worksheet_id"]
    copy_id = (await _ws(db_session, new_id)).layout_version_id
    before = await _assigned(db_session, st.layout.id)
    zones = await _zones(db_session, copy_id)
    r = await client.put(f"/api/v2/worksheets/{new_id}/object-zones", json={"items": [
        {"vocab_item_id": str(st.v_loose.id), "zone_id": str(zones["cart"].id)}]})
    assert r.status_code == 200, r.text
    after_copy = await _assigned(db_session, copy_id)
    assert (st.v_loose.id, "cart") in after_copy and len(after_copy) == len(before) + 1
    assert await _assigned(db_session, st.layout.id) == before
    n = (await db_session.execute(select(func.count()).select_from(SkuLayoutVersion).where(
        SkuLayoutVersion.process_version_id == st.ws.process_version_id))).scalar_one()
    assert n == 1


async def test_distance_after_carry_matches_the_source(client, db_session):
    st = await _station(db_session)
    rows = [st.gm(1, frm=st.v_bin, to=st.v_fixture), st.gm(2, frm=st.v_bin, to=st.v_cart)]
    assert (await client.put(f"/api/v2/worksheets/{st.ws.id}", json={"rows": rows, "base_revision": 1})).status_code == 200
    src = (await client.post(f"/api/v2/worksheets/{st.ws.id}/distance-suggestions/compute")).json()["items"]  # 草稿才能算
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id)

    def key(items: list[dict]) -> list[tuple]:
        return sorted((i["slot"], i["status"], str(i["field"]), str(i["distance_cm"]), str(i["reason"])) for i in items)

    new = (await client.post(f"/api/v2/worksheets/{out['new_worksheet_id']}/distance-suggestions/compute")).json()["items"]
    assert len(src) == len(new) > 0 and key(src) == key(new)
    assert {i["layout_version_id"] for i in src} == {str(st.layout.id)}
    copy_id = str((await _ws(db_session, out["new_worksheet_id"])).layout_version_id)
    assert {i["layout_version_id"] for i in new} == {copy_id}


@pytest.mark.parametrize("status", ["approved", "retired"])
async def test_frozen_sources_can_be_cloned_with_carry(client, db_session, status):
    st = await _station(db_session)
    await _freeze(db_session, st, status)
    out = await _clone(client, st.ws.id)
    assert out["status"] == "draft"
    assert (await _ws(db_session, out["new_worksheet_id"])).layout_version_id is not None


async def test_carry_keeps_all_distance_statuses(client, db_session):
    st = await _station(db_session)
    await _rows(client, st)
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id, {"layout_mode": "carry"})
    assert await _statuses(db_session, out["new_worksheet_id"]) == ["manual", "confirmed", "not_applicable"]


# ═════════ fresh ═════════

async def test_fresh_has_no_layout_no_assignment_no_fixture_and_keeps_manual_distance(client, db_session):
    st = await _station(db_session)
    await _rows(client, st)
    assert (await client.put(f"/api/v2/worksheets/{st.ws.id}/default-fixture",
                             json={"zone_id": str(st.z_fixture.id)})).status_code == 200
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id, {"layout_mode": "fresh"})
    assert out["layout_mode"] == "fresh"
    new_ws = await _ws(db_session, out["new_worksheet_id"])
    assert new_ws.layout_version_id is None and new_ws.default_fixture_zone_id is None
    assert (await db_session.execute(select(func.count()).select_from(SkuLayoutVersion).where(
        SkuLayoutVersion.process_version_id == new_ws.process_version_id))).scalar_one() == 0
    lay = (await client.get(f"/api/v2/worksheets/{out['new_worksheet_id']}/layout")).json()
    assert lay["layout"] is None
    assert (await client.get(f"/api/v2/worksheets/{out['new_worksheet_id']}/object-zones")).json()["items"] == []
    # Q8：只清系統算出的（confirmed）；人填的（manual、not_applicable）保留
    assert await _statuses(db_session, out["new_worksheet_id"]) == ["manual", None, "not_applicable"]
    # 來源沒被動到
    assert await _statuses(db_session, st.ws.id) == ["manual", "confirmed", "not_applicable"]
    assert (await _ws(db_session, st.ws.id)).layout_version_id == st.layout.id


# ═════════ 來源沒有設置、參數驗證 ═════════

@pytest.mark.parametrize("body", [None, {"layout_mode": "carry"}, {"layout_mode": "fresh"}, {}])
async def test_source_without_layout_makes_carry_the_same_as_fresh(client, db_session, body):
    st = await _station(db_session, attach=False)
    await _rows(client, st)
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id, body)
    assert out["layout_mode"] == "fresh"
    new_ws = await _ws(db_session, out["new_worksheet_id"])
    assert new_ws.layout_version_id is None
    assert await _statuses(db_session, out["new_worksheet_id"]) == ["manual", None, "not_applicable"]


async def test_unknown_layout_mode_is_422(client, db_session):
    st = await _station(db_session)
    r = await client.post(f"/api/v2/worksheets/{st.ws.id}/clone", json={"layout_mode": "shared"})
    assert r.status_code == 422, r.text


async def test_worksheet_list_tells_whether_a_layout_is_pinned(client, db_session):
    st = await _station(db_session)
    items = (await client.get(f"/api/v2/skus/{st.sku.id}/worksheets")).json()
    assert [i["has_layout"] for i in items] == [True]
    out = await _clone(client, st.ws.id, {"layout_mode": "fresh"})
    items = (await client.get(f"/api/v2/skus/{st.sku.id}/worksheets")).json()
    assert {i["worksheet_id"]: i["has_layout"] for i in items} == {str(st.ws.id): True, out["new_worksheet_id"]: False}


# ═════════ 欄位完整性（新增欄位時不會漏複製） ═════════

# 預期與來源不同、由 SQL 另外給值的欄位（其餘欄位必須在 layout_service 的複製清單裡）
_VERSION_DIFFERS = {"id", "process_version_id", "version_no", "base_version_id", "created_at"}
_ZONE_DIFFERS = {"id", "layout_version_id"}
_ASSIGN_DIFFERS = {"layout_version_id", "zone_id"}  # zone_id 依區域編號對到複本的區域


@pytest.mark.parametrize(("table", "copied", "differs"), [
    (SkuLayoutVersion.__table__, layout._CLONE_VERSION_COLS, _VERSION_DIFFERS),
    (SkuZone.__table__, layout._CLONE_ZONE_COLS, _ZONE_DIFFERS),
    (SkuObjectZone.__table__, layout._CLONE_ASSIGN_COLS, _ASSIGN_DIFFERS),
], ids=lambda v: getattr(v, "name", None))
def test_every_column_is_copied_or_deliberately_different(table, copied, differs):
    cols = {c.name for c in table.columns}
    assert not set(copied) & differs, "複製清單與「預期不同」清單不能重疊"
    assert set(copied) | differs == cols, f"{table.name} 欄位有變：新增欄位要加進複製清單或說明為何不同"


async def _values(db_session, table, cols, where) -> list[tuple]:
    r = await db_session.execute(select(*[table.c[c] for c in cols]).where(where))
    return sorted(tuple(map(str, row)) for row in r.all())


async def test_copied_columns_hold_the_same_values_in_the_copy(client, db_session):
    st = await _station(db_session)
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id)
    copy_id = (await _ws(db_session, out["new_worksheet_id"])).layout_version_id
    for table, cols, key, n in ((SkuLayoutVersion.__table__, layout._CLONE_VERSION_COLS, "id", 1),
                                (SkuZone.__table__, layout._CLONE_ZONE_COLS, "layout_version_id", 3),
                                (SkuObjectZone.__table__, layout._CLONE_ASSIGN_COLS, "layout_version_id", 4)):
        src = await _values(db_session, table, cols, table.c[key] == st.layout.id)
        new = await _values(db_session, table, cols, table.c[key] == copy_id)
        assert src == new and len(src) == n, table.name


# ═════════ copy_version_for_clone 直接呼叫 ═════════

async def _new_pv(db_session, st: Station, version_no: str = "v9") -> ProcessVersion:
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=st.sku.id, version_no=version_no, status="draft", created_by="IEC141289")
    db_session.add(pv)
    await db_session.flush()
    return pv


async def test_copy_of_a_missing_source_raises_layout_not_found(db_session):
    st = await _station(db_session)
    pv = await _new_pv(db_session, st)
    with pytest.raises(layout.LayoutNotFound):
        await layout.copy_version_for_clone(db_session, uuid.uuid4(), pv.id, None)
    await db_session.rollback()


async def test_fixture_zone_of_another_version_maps_to_none(db_session):
    """治具區必須是來源版本自己的區域；別的版本的區域（或類別對不上）不帶。複製時類別原樣保留，所以只剩這條路會是 None。"""
    st = await _station(db_session)
    other, other_zones = await make_layout(db_session, st.sku.id, [("fixture", "fixture", (1, 1, 1))])
    pv = await _new_pv(db_session, st)
    new_id, fixture = await layout.copy_version_for_clone(db_session, st.layout.id, pv.id, other_zones["fixture"].id)
    assert fixture is None
    _, ok = await layout.copy_version_for_clone(db_session, st.layout.id, (await _new_pv(db_session, st, "v10")).id,
                                                st.z_fixture.id)
    assert ok is not None and new_id
    await db_session.rollback()


# ═════════ fresh：列上的距離數值留著（Q8） ═════════

async def test_fresh_keeps_cycle_slot_distances_and_only_clears_the_status(client, db_session):
    st = await _station(db_session)
    rows = [st.gm(1, frm=st.v_bin, to=st.v_fixture, distance_status="confirmed")]
    rows[0]["cycle"]["a3"]["reach_cm"] = 37
    assert (await client.put(f"/api/v2/worksheets/{st.ws.id}", json={"rows": rows, "base_revision": 1})).status_code == 200
    await _freeze(db_session, st)
    out = await _clone(client, st.ws.id, {"layout_mode": "fresh"})

    async def slots(ws_id):
        return list((await db_session.execute(
            select(MostCycle.slot_inputs, WiRow.distance_status).join(WiRow, WiRow.id == MostCycle.wi_row_id)
            .where(WiRow.worksheet_id == uuid.UUID(str(ws_id))).order_by(WiRow.seq_no))).all())

    (src_slots, src_status), = await slots(st.ws.id)
    (new_slots, new_status), = await slots(out["new_worksheet_id"])
    assert new_slots["a3"]["reach_cm"] == src_slots["a3"]["reach_cm"] == 37 and new_slots["a0"] == src_slots["a0"]
    assert (src_status, new_status) == ("confirmed", None)
