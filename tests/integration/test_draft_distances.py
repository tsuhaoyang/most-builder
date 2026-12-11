"""步驟 1 的物件歸區與計算子步驟（ADR-040 D1／D3，V3）：真 DB＋真 app；區域座標直接寫進 DB（等同同步過）。

鎖住的事：
- 物件清單：只看未寫入的草稿；同一物件合併、數草稿數；附歸區、候選、AI 推定；沒有物件的草稿另外計數。
- 計算：A 與步驟 2 同規則（人→從哪裡、從→到、到→人；門檻內 reach、超過 foot）；B 依高度：低於彎腰門檻建議 b_bend、
  高於伸高門檻需 IE 裁決、範圍內把 b_bend 改回 b_none；A 全部填入 → 距離狀態 confirmed；算不出來 → 不動、記原因。
- 只算待確認的草稿；人改過的格位保留（只覆蓋上次計算填的）；解析不完整且沒人補過的草稿仍擋 DRAFT_INCOMPLETE。
- 權限（viewer 403）、凍結版本 409。
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from ddm_v2.models.v2.wi_draft import WiDraftRow

pytestmark = pytest.mark.integration


class World:
    async def build(self, db_session, *, status: str = "draft"):
        from ddm_v2.models.v2.org import Product, Site, Sku
        from ddm_v2.models.v2.vocab import WorkVocabItem
        from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
        from ddm_v2.models.v2.zone import SkuObjectZone, SkuPlacementSnapshot, SkuZone, ZoneCategory
        from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
        from ddm_v2.services.v2.rule_set_service import get_active_rule_set

        site = Site(id=uuid.uuid4(), external_code=f"V3-{uuid.uuid4().hex[:6]}", name_zh="V3")
        db_session.add(site)
        await db_session.flush()
        product = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
        db_session.add(product)
        await db_session.flush()
        sku = Sku(id=uuid.uuid4(), product_id=product.id, sku_code=f"S-{uuid.uuid4().hex[:6]}", name_zh="S")
        db_session.add(sku)
        await db_session.flush()
        rs = await get_active_rule_set(db_session)
        self.rs_code = rs.code
        pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status=status, created_by="IEC141289")
        ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", default_rule_set_id=rs.id,
                           modeling_policy_version_id=MODELING_FACTORY_V1_ID, level_policy_version_id=LEVEL_FACTORY_V1_ID,
                           revision_no=1)
        db_session.add_all([pv, ws])
        await db_session.flush()
        snap = SkuPlacementSnapshot(id=uuid.uuid4(), sku_id=sku.id, dsx_station_id="st", placement_revision=1,
                                    placement_count=3, placements=[], synced_by="t")
        db_session.add(snap)
        await db_session.flush()
        cat = (await db_session.execute(select(ZoneCategory).where(ZoneCategory.code == "incoming"))).scalar_one()

        def zone(name, xyz):
            return SkuZone(id=uuid.uuid4(), sku_id=sku.id, category_id=cat.id, name=name, dsx_object_id=name,
                           center_x=Decimal(str(xyz[0])), center_y=Decimal(str(xyz[1])), center_z=Decimal(str(xyz[2])),
                           center_snapshot_id=snap.id, created_by="t")

        # 預設建模政策 v1：人端偏移 [0,0,140]（舊肩高）、門檻 70；B 門檻用預設 50／150
        z_low, z_mid, z_high = zone("低", (0, 40, 30)), zone("中", (0, 20, 100)), zone("高", (0, 30, 170))
        db_session.add_all([z_low, z_mid, z_high])
        await db_session.flush()

        def vocab(kind, name):
            return WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=f"{name}{uuid.uuid4().hex[:4]}")

        self.v_low, self.v_mid, self.v_high = vocab("from", "地上料盒"), vocab("to", "治具"), vocab("to", "上層架")
        self.v_obj, self.v_loose = vocab("object", "零件"), vocab("to", "沒歸區")
        db_session.add_all([self.v_low, self.v_mid, self.v_high, self.v_obj, self.v_loose])
        await db_session.flush()
        for v, z in ((self.v_low, z_low), (self.v_mid, z_mid), (self.v_high, z_high), (self.v_obj, z_mid)):
            db_session.add(SkuObjectZone(sku_id=sku.id, vocab_item_id=v.id, zone_id=z.id, assigned_by="t"))
        await db_session.commit()
        self.ws_id, self.sku_id, self.z_mid_id = ws.id, sku.id, z_mid.id
        return self

    def gm(self, *, frm=None, to=None, obj=None, b1="b_none") -> dict:
        return {"hand": "RH", "frequency": 1, "narrative": "n",
                "object_vocab_id": str(obj.id) if obj else None, "from_vocab_id": str(frm.id) if frm else None,
                "to_vocab_id": str(to.id) if to else None,
                "cycle": {"seq": "GM", "rule_set_code": self.rs_code, "a0": {"reach_cm": 99}, "b1": {"b_code": b1},
                          "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 99}, "b4": {"b_code": "b_bend"},
                          "p5": {"p_base_code": "p_place_none"}, "a6": {"reach_cm": 99}}}


async def _add(client, ws_id, contents) -> list[dict]:
    r = await client.post(f"/api/v2/worksheets/{ws_id}/drafts", json={"items": [{"content": c} for c in contents]})
    assert r.status_code == 201, r.text
    return r.json()["items"]


async def _as_parsed(db_session, drafts: list[dict]) -> None:
    """把手動建的草稿當成解析產生的（記下解析當下的格位值），格位裡的 99 就是「AI 的估計」。"""
    from ddm_v2.services.v2.wi_draft_service import slot_values

    for d in drafts:
        row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
        row.parse_snapshot = {"complete": True, "parsed_slots": slot_values(row.content["cycle"])}
    await db_session.commit()


async def _compute(client, ws_id, **body):
    return await client.post(f"/api/v2/worksheets/{ws_id}/drafts/compute-distances", json=body)


async def _drafts(client, ws_id) -> dict[str, dict]:
    return {d["id"]: d for d in (await client.get(f"/api/v2/worksheets/{ws_id}/drafts")).json()["items"]}


async def _viewer(client) -> dict:
    emp = f"UT_V3_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users", json={"employee_no": emp, "display_name": emp, "roles": []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


async def test_objects_list_merges_and_counts_drafts(client, db_session):
    w = await World().build(db_session)
    await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj), w.gm(frm=w.v_low, to=w.v_loose), w.gm()])
    r = await client.get(f"/api/v2/worksheets/{w.ws_id}/drafts/objects")
    assert r.status_code == 200, r.text
    body = r.json()
    got = {o["vocab_item_id"]: o for o in body["objects"]}
    assert got[str(w.v_low.id)]["draft_count"] == 2 and got[str(w.v_low.id)]["roles"] == ["from"]
    assert got[str(w.v_loose.id)]["zone_id"] is None
    assert body["objects"][0]["vocab_item_id"] == str(w.v_loose.id), "沒歸區的排前面"
    assert got[str(w.v_mid.id)]["zone_id"] == str(w.z_mid_id)
    assert body["drafts_without_object"] == 1
    assert (await client.get(f"/api/v2/worksheets/{w.ws_id}/drafts/objects",
                             headers=await _viewer(client))).status_code == 403


async def test_compute_fills_a_and_b_and_confirms_distance(client, db_session):
    w = await World().build(db_session)
    (low_mid, mid_high, loose) = await _add(client, w.ws_id, [
        w.gm(frm=w.v_low, to=w.v_mid), w.gm(frm=w.v_mid, to=w.v_high, b1="b_bend"), w.gm(frm=w.v_low, to=w.v_loose)])
    await _as_parsed(db_session, [low_mid, mid_high, loose])
    r = await _compute(client, w.ws_id)
    assert r.status_code == 200, r.text
    rows = {x["draft_id"]: x for x in r.json()["rows"]}
    d = await _drafts(client, w.ws_id)

    c = d[low_mid["id"]]["content"]
    # 人 (0,0,140) → 低 (0,40,30)：√(40²+110²)=117.0 > 70 → foot；低→中：√(20²+70²)=72.8 → foot；中→人：√(20²+40²)=44.7 → reach
    assert c["cycle"]["a0"] == {**c["cycle"]["a0"], "reach_cm": 0, "foot_cm": 117.0}
    assert c["cycle"]["a3"]["foot_cm"] == 72.8 and c["cycle"]["a6"]["reach_cm"] == 44.7
    assert c["cycle"]["b1"]["b_code"] == "b_bend", "取物處 30 cm < 50 → 彎腰"
    assert c["cycle"]["b4"]["b_code"] == "b_none", "放置處 100 cm 在範圍內，b_bend 改回 b_none"
    assert c["distance_status"] == "confirmed"
    assert rows[low_mid["id"]]["status"] == "computed"
    snap = d[low_mid["id"]]["parse_snapshot"]["distance"]
    assert {s["slot"]: s["status"] for s in snap["slots"]} == {"a0": "suggested", "a3": "suggested", "a6": "suggested"}

    c2 = d[mid_high["id"]]["content"]
    assert c2["cycle"]["b1"]["b_code"] == "b_none", "取物處 100 cm：b_bend → b_none"
    b4 = next(b for b in rows[mid_high["id"]]["b"] if b["slot"] == "b4")
    assert (b4["status"], b4["reason"]) == ("needs_ie", "above_overhead")
    assert c2["cycle"]["b4"]["b_code"] == "b_bend", "伸高：需 IE 裁決，不改"

    c3 = d[loose["id"]]["content"]
    assert c3.get("distance_status") is None, "有算不出來的格位 → 距離狀態不動"
    a6 = next(s for s in rows[loose["id"]]["slots"] if s["slot"] == "a6")
    assert (a6["status"], a6["reason"]) == ("unavailable", "not_assigned")
    assert c3["cycle"]["a6"]["reach_cm"] == 99, "算不出來的格位保留原值"


async def test_confirmed_and_human_edited_slots_are_kept(client, db_session):
    w = await World().build(db_session)
    a, b = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid), w.gm(frm=w.v_mid, to=w.v_mid)])
    await _as_parsed(db_session, [a, b])
    assert (await client.post(f"/api/v2/worksheets/{w.ws_id}/drafts/confirm",
                              json={"draft_ids": [a["id"]]})).status_code == 200
    assert (await _compute(client, w.ws_id)).status_code == 200
    d = await _drafts(client, w.ws_id)
    assert d[a["id"]]["content"]["cycle"]["a0"]["reach_cm"] == 99, "已確認的不動"
    assert d[b["id"]]["content"]["cycle"]["a0"]["reach_cm"] != 99
    # 人改了 b 的 a0 → 再算一次：a0 保留人填的值，其他格照算
    content = d[b["id"]]["content"]
    content["cycle"]["a0"] = {"reach_cm": 12, "foot_cm": 0}
    p = await client.patch(f"/api/v2/worksheet-drafts/{b['id']}", json={"content": content})
    assert p.status_code == 200, p.text
    r = await _compute(client, w.ws_id, draft_ids=[b["id"]])
    row = r.json()["rows"][0]
    assert {s["slot"]: s["status"] for s in row["slots"]}["a0"] == "kept_manual"
    d = await _drafts(client, w.ws_id)
    assert d[b["id"]]["content"]["cycle"]["a0"]["reach_cm"] == 12
    assert d[b["id"]]["content"]["distance_status"] == "manual" == row["distance_status"]


async def test_unfilled_incomplete_draft_stays_blocked_after_compute(client, db_session):
    from ddm_v2.services.v2.wi_draft_service import cycle_hash

    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid)])
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.parse_snapshot = {"complete": False, "cycle_hash": cycle_hash(row.content["cycle"])}
    await db_session.commit()
    assert (await _compute(client, w.ws_id)).status_code == 200
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/drafts/confirm", json={"draft_ids": [d["id"]]})
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "DRAFT_INCOMPLETE", r.text


async def test_compute_needs_analyst_and_draft_version(client, db_session):
    w = await World().build(db_session)
    assert (await client.post(f"/api/v2/worksheets/{w.ws_id}/drafts/compute-distances", json={},
                              headers=await _viewer(client))).status_code == 403
    frozen = await World().build(db_session, status="approved")
    r = await _compute(client, frozen.ws_id)
    assert r.status_code == 409, r.text


async def test_edited_but_never_computed_draft_still_gets_distances(client, db_session):
    """審查 B1：人只改了敘述或手別（updated_by 有值），距離格位仍是解析的值 → 照算，不會變成「手動」。"""
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid)])
    await _as_parsed(db_session, [d])
    content = (await _drafts(client, w.ws_id))[d["id"]]["content"]
    content["hand"] = "LH"
    assert (await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": content})).status_code == 200
    row = (await _compute(client, w.ws_id)).json()["rows"][0]
    assert {s["slot"]: s["status"] for s in row["slots"]} == {"a0": "suggested", "a3": "suggested", "a6": "suggested"}
    assert row["distance_status"] == "confirmed"


async def test_manual_draft_values_are_kept_and_marked_manual(client, db_session):
    """手填草稿（沒有解析紀錄）：非空的格位是人填的 → 保留；空的格位照算。"""
    w = await World().build(db_session)
    c = w.gm(frm=w.v_mid, to=w.v_mid)
    c["cycle"]["a3"] = {"reach_cm": 0}
    c["cycle"]["a6"] = {"reach_cm": 0}
    (d,) = await _add(client, w.ws_id, [c])
    row = (await _compute(client, w.ws_id)).json()["rows"][0]
    assert {s["slot"]: s["status"] for s in row["slots"]} == {"a0": "kept_manual", "a3": "suggested", "a6": "suggested"}
    assert row["distance_status"] == "manual"
    cyc = (await _drafts(client, w.ws_id))[d["id"]]["content"]["cycle"]
    assert cyc["a0"]["reach_cm"] == 99 and cyc["a3"]["reach_cm"] == 0.0 and cyc["a6"]["reach_cm"] > 0


async def test_human_set_status_is_kept_and_unassigned_zone_clears_computed_values(client, db_session):
    """審查 B2：人標的「此動作無距離」不被計算改掉；上次計算填、這次算不出來的格位清回空值、撤回「已確認」。"""
    w = await World().build(db_session)
    na, d = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid), w.gm(frm=w.v_obj, to=w.v_mid)])
    await _as_parsed(db_session, [na, d])
    content = (await _drafts(client, w.ws_id))[na["id"]]["content"]
    content["distance_status"] = "not_applicable"
    assert (await client.patch(f"/api/v2/worksheet-drafts/{na['id']}", json={"content": content})).status_code == 200
    rows = {r["draft_id"]: r for r in (await _compute(client, w.ws_id)).json()["rows"]}
    assert rows[na["id"]]["distance_status"] == "not_applicable"
    assert rows[d["id"]]["distance_status"] == "confirmed"
    # 取消物件的歸區 → 再算：a0（人→目標物）算不出來 → 清回空值、撤回已確認
    r = await client.put(f"/api/v2/skus/{w.sku_id}/object-zones",
                         json={"items": [{"vocab_item_id": str(w.v_obj.id), "zone_id": None}]})
    assert r.status_code == 200, r.text
    row = next(x for x in (await _compute(client, w.ws_id)).json()["rows"] if x["draft_id"] == d["id"])
    assert {s["slot"]: s["status"] for s in row["slots"]}["a0"] == "unavailable"
    assert row["distance_status"] is None
    cyc = (await _drafts(client, w.ws_id))[d["id"]]["content"]["cycle"]
    assert cyc["a0"]["reach_cm"] == 0 and cyc["a0"]["foot_cm"] == 0


async def test_empty_draft_ids_is_rejected(client, db_session):
    w = await World().build(db_session)
    assert (await _compute(client, w.ws_id, draft_ids=[])).status_code == 422
