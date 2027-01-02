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

import pytest
from _layout_builders import assign, make_layout
from sqlalchemy import text

from ddm_v2.models.v2.row_record import RowEvent
from ddm_v2.models.v2.wi_draft import WiDraftRow

pytestmark = pytest.mark.integration


class World:
    async def build(self, db_session, *, status: str = "draft"):
        from ddm_v2.models.v2.org import Product, Site, Sku
        from ddm_v2.models.v2.vocab import WorkVocabItem
        from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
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
        # 預設建模政策 v1：人端偏移 [0,0,140]（舊肩高）、門檻 70；B 門檻用預設 50／150
        layout, zs = await make_layout(
            db_session, sku.id, [("低", "pick", (0, 40, 30)), ("中", "pick", (0, 20, 100)), ("高", "pick", (0, 30, 170))],
            commit=False, worksheet_id=ws.id)
        z_low, z_mid, z_high = zs["低"], zs["中"], zs["高"]
        self.layout_id = layout.id

        def vocab(kind, name):
            return WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=f"{name}{uuid.uuid4().hex[:4]}")

        self.v_low, self.v_mid, self.v_high = vocab("from", "地上料盒"), vocab("to", "治具"), vocab("to", "上層架")
        self.v_obj, self.v_loose = vocab("object", "零件"), vocab("to", "沒歸區")
        db_session.add_all([self.v_low, self.v_mid, self.v_high, self.v_obj, self.v_loose])
        await db_session.flush()
        for v, z in ((self.v_low, z_low), (self.v_mid, z_mid), (self.v_high, z_high), (self.v_obj, z_mid)):
            assign(db_session, layout.id, v.id, z.id)
        await db_session.commit()
        self.ws_id, self.sku_id, self.z_mid_id, self.z_low_id = ws.id, sku.id, z_mid.id, z_low.id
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
                             headers=await _viewer(client))).status_code == 404  # viewer 看不到別人的草稿（Q2 改判）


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
    # 改版前已確認、還沒寫入的草稿（舊資料）：計算不動它
    await db_session.execute(text(
        "UPDATE wi_draft_rows SET status='confirmed', confirmed_by='IEC141289', confirmed_at=NOW() WHERE id=:i"),
        {"i": uuid.UUID(a["id"])})
    await db_session.commit()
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
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "ROWS_BLOCKED", r.text
    codes = {c for x in r.json()["error"]["detail"]["rows"] for c in x["codes"]}
    assert "parse_incomplete" in codes


async def test_compute_needs_analyst_and_draft_version(client, db_session):
    w = await World().build(db_session)
    assert (await client.post(f"/api/v2/worksheets/{w.ws_id}/drafts/compute-distances", json={},
                              headers=await _viewer(client))).status_code == 404  # 守門先於角色門檻（Q2 改判）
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
    # d：沒有從哪裡 → 起點用目標物（零件當 GM 目標物用自己的拿料區；ADR-043 D2）
    na, d = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid), w.gm(obj=w.v_obj, to=w.v_mid)])
    await _as_parsed(db_session, [na, d])
    content = (await _drafts(client, w.ws_id))[na["id"]]["content"]
    content["distance_status"] = "not_applicable"
    assert (await client.patch(f"/api/v2/worksheet-drafts/{na['id']}", json={"content": content})).status_code == 200
    rows = {r["draft_id"]: r for r in (await _compute(client, w.ws_id)).json()["rows"]}
    assert rows[na["id"]]["distance_status"] == "not_applicable"
    assert rows[d["id"]]["distance_status"] == "confirmed"
    # 取消物件的歸區 → 再算：a0（人→目標物）算不出來 → 清回空值、撤回已確認
    r = await client.put(f"/api/v2/worksheets/{w.ws_id}/object-zones",
                         json={"items": [{"vocab_item_id": str(w.v_obj.id), "zone_id": None}]})
    assert r.status_code == 200, r.text
    row = next(x for x in (await _compute(client, w.ws_id)).json()["rows"] if x["draft_id"] == d["id"])
    assert {s["slot"]: s["status"] for s in row["slots"]}["a0"] == "unavailable"
    assert row["distance_status"] is None
    cyc = (await _drafts(client, w.ws_id))[d["id"]]["content"]["cycle"]
    assert cyc["a0"]["reach_cm"] == 0 and cyc["a0"]["foot_cm"] == 0


@pytest.mark.parametrize("touch", ["untouched", "wi_group", "g", "zone_without_recompute"])
async def test_confirm_blocks_rows_whose_distance_cannot_be_computed(client, db_session, touch):
    """算過一次、之後改歸區變成算不出來：不管有沒有再動過，確認全部重算後都要擋（之前會寫入缺距離的列）。
    先標「手動」的列也一樣（Q4＝A，Howard 2027-01-01：取消距離狀態並擋下）；「此動作無距離」與算得出來的列不受影響。"""
    w = await World().build(db_session)
    gone, fine, na, manual = await _add(client, w.ws_id, [
        w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj), w.gm(frm=w.v_high, to=w.v_high),
        {**w.gm(frm=w.v_low, to=w.v_mid), "distance_status": "not_applicable"}, {**w.gm(frm=w.v_low, to=w.v_mid), "distance_status": "manual"}])
    await _as_parsed(db_session, [gone, fine, na, manual])
    assert (await _compute(client, w.ws_id)).status_code == 200
    # 「到哪裡」改到最低的區：收回的距離超過門檻，要 IE 決定，系統不標狀態
    objects = (await client.get(f"/api/v2/worksheets/{w.ws_id}/drafts/objects")).json()["objects"]
    low = next(o["zone_id"] for o in objects if o["vocab_item_id"] == str(w.v_low.id))
    r = await client.put(f"/api/v2/worksheets/{w.ws_id}/object-zones",
                         json={"items": [{"vocab_item_id": str(w.v_mid.id), "zone_id": low}]})
    assert r.status_code == 200, r.text
    if touch != "zone_without_recompute":
        assert (await _compute(client, w.ws_id)).status_code == 200
        now = await _drafts(client, w.ws_id)
        c = now[gone["id"]]["content"]
        assert c.get("distance_status") is None and now[manual["id"]]["content"].get("distance_status") is None
        if touch == "wi_group":
            c["wi_group"] = "換名稱"
        elif touch == "g":
            c["cycle"]["g2"] = {"g_code": "g_pick_collect"}
        if touch != "untouched":
            assert (await client.patch(f"/api/v2/worksheet-drafts/{gone['id']}", json={"content": c})).status_code == 200
    await _confirm_only_blocks(client, w.ws_id, gone["id"], manual["id"])
    if touch == "zone_without_recompute":
        # 被擋時整筆復原，畫面上還是舊的距離：這時標「手動」不算看過清空的 0，仍要擋
        await _edit(client, w, gone["id"], distance_status="manual")
        await _confirm_only_blocks(client, w.ws_id, gone["id"], manual["id"])
        assert (await _compute(client, w.ws_id)).status_code == 200
    # 看過之後補上狀態就可以寫入，其他兩列（算得出來、無距離）本來就不受影響
    for d in (gone, manual):
        await _edit(client, w, d["id"], distance_status="manual")
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 200, r.text


async def _put_zone(client, w, vocab, zone_id):
    r = await client.put(f"/api/v2/worksheets/{w.ws_id}/object-zones", json={"items": [{"vocab_item_id": str(vocab.id), "zone_id": str(zone_id) if zone_id else None}]})
    assert r.status_code == 200, r.text


async def _edit(client, w, draft_id, **changes):
    c = (await _drafts(client, w.ws_id))[draft_id]["content"]
    for k, v in changes.items():
        if k in ("a3", "a6"):
            c["cycle"][k] = v
        else:
            c[k] = v
    r = await client.patch(f"/api/v2/worksheet-drafts/{draft_id}", json={"content": c})
    assert r.status_code == 200, r.text


def _lengths(d: dict) -> dict[str, float]:
    return {k: (d["content"]["cycle"][k].get("reach_cm") or 0) + (d["content"]["cycle"][k].get("foot_cm") or 0) for k in ("a3", "a6")}


@pytest.mark.parametrize("parsed", [99, 0], ids=["parsed_99", "parsed_0"])
@pytest.mark.parametrize("how,after", [
    ("untouched", "refilled"), ("uncomputable_twice", "refilled"), ("other_field", "refilled"), ("manual_before", "refilled"),
    ("zero_marked_manual", "kept"), ("zero_marked_no_distance", "kept"), ("typed_5", "typed"),
])
async def test_a_slot_the_system_cleared_is_filled_again_once_it_can_be_computed(client, db_session, parsed, how, after):
    """算得出 → 算不出（系統清成 0）→ 又算得出：系統清的 0 要重新填；人認可的 0、人填的值要留著（再算幾次都一樣）。"""
    w = await World().build(db_session)
    content = w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)
    for slot in ("a0", "a3", "a6"):
        content["cycle"][slot] = {"reach_cm": parsed}
    (d,) = await _add(client, w.ws_id, [content])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    first = (await _drafts(client, w.ws_id))[d["id"]]
    want = _lengths(first)
    assert first["content"]["distance_status"] == "confirmed" and min(want.values()) > 0
    if how == "manual_before":
        await _edit(client, w, d["id"], distance_status="manual")

    await _put_zone(client, w, w.v_mid, None)  # 「到哪裡」沒有歸區：A3、A6 都算不出來
    assert (await _compute(client, w.ws_id)).status_code == 200
    emptied = (await _drafts(client, w.ws_id))[d["id"]]
    assert _lengths(emptied) == {"a3": 0, "a6": 0} and emptied["content"]["distance_status"] is None
    if how == "uncomputable_twice":
        assert (await _compute(client, w.ws_id)).status_code == 200
    elif how == "other_field":
        await _edit(client, w, d["id"], wi_group="換名稱")
    elif how == "zero_marked_manual":
        await _edit(client, w, d["id"], distance_status="manual")
        assert (await _compute(client, w.ws_id)).status_code == 200  # 還算不出來時再算一次，也不能忘記是人認可的
    elif how == "zero_marked_no_distance":
        await _edit(client, w, d["id"], distance_status="not_applicable")
    elif how == "typed_5":
        await _edit(client, w, d["id"], a3={"reach_cm": 5}, a6={"reach_cm": 5})

    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    for _ in range(3):
        assert (await _compute(client, w.ws_id)).status_code == 200
        now = (await _drafts(client, w.ws_id))[d["id"]]
        assert _lengths(now) == {"refilled": want, "kept": {"a3": 0, "a6": 0}, "typed": {"a3": 5, "a6": 5}}[after]
    assert now["content"]["distance_status"] == {
        "zero_marked_no_distance": "not_applicable"}.get(how, "confirmed" if after == "refilled" else "manual")


async def test_saving_another_field_does_not_ask_for_a_recompute(client, db_session):
    """計算寫 0、存檔讀回 0.0 是同一個值：只改作業名稱不會變成「要重算」；改了輸入才會，重算後消失。"""
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)])
    await _as_parsed(db_session, [d])

    async def stale() -> bool:
        items = (await client.get(f"/api/v2/worksheets/{w.ws_id}/work-rows")).json()["items"]
        return "compute_stale" in {i["code"] for i in items[0]["issues"]}

    assert (await _compute(client, w.ws_id)).status_code == 200
    assert not await stale()
    await _edit(client, w, d["id"], wi_group="換名稱")
    assert not await stale()
    await _edit(client, w, d["id"], to_vocab_id=str(w.v_low.id))
    assert await stale()
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert not await stale()


async def _status(client, w, draft_id):
    return (await _drafts(client, w.ws_id))[draft_id]["content"]["distance_status"]


async def _parsed_row(client, db_session, **vocab) -> tuple[World, dict]:
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(**{k: getattr(w, v) for k, v in vocab.items()})])
    await _as_parsed(db_session, [d])
    return w, d


async def test_manual_distances_typed_by_a_person_survive_a_zone_change(client, db_session):
    """Q4：人自己填的 A 值不可清掉；算不出來的格位都是人填的，「手動」也不取消。只要有一格是系統清掉的就取消，人填的那格照樣留著。"""
    w, d = await _parsed_row(client, db_session, frm="v_low", to="v_mid", obj="v_obj")
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], a3={"reach_cm": 12}, distance_status="manual")
    await _put_zone(client, w, w.v_mid, None)
    for _ in range(2):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert _lengths((await _drafts(client, w.ws_id))[d["id"]]) == {"a3": 12, "a6": 0}
        assert await _status(client, w, d["id"]) is None
    # 補上自己的距離並重新標示：之後怎麼重算都不動
    await _edit(client, w, d["id"], a6={"reach_cm": 7}, distance_status="manual")
    for _ in range(3):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert _lengths((await _drafts(client, w.ws_id))[d["id"]]) == {"a3": 12, "a6": 7}
        assert await _status(client, w, d["id"]) == "manual"


@pytest.mark.parametrize("parsed", [99, 0], ids=["parsed_99", "parsed_0"])
async def test_manual_is_cancelled_once_and_never_again_after_a_person_accepts(client, db_session, parsed):
    """從沒算出來過的格位（系統沒有清，值還是解析的）：「手動」第一次重算取消，人看過再標就算認可，不會永遠擋住。"""
    w = await World().build(db_session)
    content = {**w.gm(frm=w.v_low, to=w.v_loose), "distance_status": "manual"}
    for slot in ("a0", "a3", "a6"):
        content["cycle"][slot] = {"reach_cm": parsed}
    (d,) = await _add(client, w.ws_id, [content])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _status(client, w, d["id"]) is None
    await _edit(client, w, d["id"], distance_status="manual")
    for n in range(3):
        if n == 1:  # 中間改了會讓計算過期的欄位
            await _edit(client, w, d["id"], object_vocab_id=str(w.v_obj.id))
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _status(client, w, d["id"]) == "manual", n
    # 歸區後系統填進去，之後又算不出來：這是新的變動，要再看一次
    await _put_zone(client, w, w.v_loose, w.z_mid_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert _lengths((await _drafts(client, w.ws_id))[d["id"]])["a6"] > 0
    await _put_zone(client, w, w.v_loose, None)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _status(client, w, d["id"]) is None


async def test_manual_cancelled_then_zoned_again_is_confirmed_by_the_system(client, db_session):
    """人補歸區：又算得出來，系統重新填並標「已確認」，可以寫入。"""
    w, d = await _parsed_row(client, db_session, frm="v_low", to="v_mid", obj="v_obj")
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], distance_status="manual")
    await _put_zone(client, w, w.v_mid, None)
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 409 and await _status(client, w, d["id"]) == "manual", "被擋時整筆復原"
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 200, r.text


async def test_a_hand_entered_draft_marked_manual_keeps_its_status(client, db_session):
    """手動新增、沒有解析值的草稿：系統沒給過任何值，留空也是人決定的，「手動」不取消；系統算出來過、又算不出來才取消。"""
    w = await World().build(db_session)
    content = {**w.gm(frm=w.v_low, to=w.v_loose), "distance_status": "manual"}
    content["cycle"].update({slot: {"reach_cm": 0} for slot in ("a0", "a3", "a6")})
    (d,) = await _add(client, w.ws_id, [content])
    for zone, want in ((None, "manual"), (w.z_mid_id, "manual"), (None, None)):
        await _put_zone(client, w, w.v_loose, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _status(client, w, d["id"]) == want, zone


def _cm(w, parsed: float) -> dict:
    return {"hand": "RH", "frequency": 1, "narrative": "n", "from_vocab_id": str(w.v_low.id), "to_vocab_id": str(w.v_mid.id), "cycle": {
        "seq": "CM", "rule_set_code": w.rs_code, "a0": {"reach_cm": parsed}, "b1": {"b_code": "b_none"}, "g2": {"g_code": "g_grasp"},
        "m3": {"m_components": [{"verb_code": "m_push", "distance_cm": parsed}]}, "x4": {"x_code": "x_none"}, "i5": {"i_code": "i_none"},
        "a6": {"reach_cm": parsed}}}


async def _kept(client, w, draft_id, slot) -> float:
    from ddm_v2.services.v2.wi_draft_service import slot_values

    return sum(slot_values((await _drafts(client, w.ws_id))[draft_id]["content"]["cycle"])[slot])


async def _typed(client, db_session, seq: str, parsed: float, typed: float, slot: str) -> tuple[World, dict]:
    """系統先算出一個值，人改成 `typed`（等於解析值）並標「手動」。"""
    w = await World().build(db_session)
    content = _cm(w, parsed)
    if seq == "GM":
        content = w.gm(frm=w.v_low, to=w.v_mid)
        content["cycle"].update({s: {"reach_cm": parsed} for s in ("a0", "a3", "a6")})
    (d,) = await _add(client, w.ws_id, [content])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _kept(client, w, d["id"], slot) not in (typed, 0)
    c = (await _drafts(client, w.ws_id))[d["id"]]["content"]
    if slot == "m3":
        c["cycle"]["m3"]["m_components"][0]["distance_cm"] = typed
    else:
        c["cycle"][slot] = {"reach_cm": typed}
    await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": {**c, "distance_status": "manual"}})
    return w, d


@pytest.mark.parametrize("value", [0, 33], ids=["zero", "same_as_parsed"])
@pytest.mark.parametrize("seq,slot", [("GM", "a6"), ("GM", "a3"), ("CM", "m3"), ("CM", "a6")])
@pytest.mark.parametrize("computable", [True, False])
async def test_a_value_typed_by_a_person_is_never_taken_back(client, db_session, seq, slot, value, computable):
    """人填的值剛好等於解析值（常見的是 0）：重算幾次都是人填的，不蓋掉、不取消「手動」。"""
    w, d = await _typed(client, db_session, seq, value, value, slot)
    if not computable:
        await _put_zone(client, w, w.v_mid, None)
        assert (await _compute(client, w.ws_id)).status_code == 200
        now = (await _drafts(client, w.ws_id))[d["id"]]["content"]["cycle"]  # 其他算不出來的格位也由人填，才只看這一格
        for other in ("a3", "a6", "m3"):
            if other == slot or other not in now or (seq, other) in (("GM", "m3"), ("CM", "a3")):
                continue
            if other == "m3":
                now["m3"]["m_components"][0]["distance_cm"] = 7
            else:
                now[other] = {"reach_cm": 7}
        c = (await _drafts(client, w.ws_id))[d["id"]]["content"]
        await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": {**c, "cycle": now, "distance_status": "manual"}})
    for n in range(3):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert (await _kept(client, w, d["id"], slot), await _status(client, w, d["id"])) == (value, "manual"), n
    if computable:
        r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
        assert r.status_code == 200, r.text
    else:  # 之後又算得出來，也不蓋掉
        await _put_zone(client, w, w.v_mid, w.z_mid_id)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _kept(client, w, d["id"], slot) == value


async def _old_snapshot(db_session, draft_id, *, drop=(), **distance) -> None:
    """把快照改成舊版留下的樣子，並讓計算過期（規則版本不同）。"""
    row = await db_session.get(WiDraftRow, uuid.UUID(draft_id), populate_existing=True)
    dist = {k: v for k, v in {**row.parse_snapshot["distance"], **distance}.items() if k not in drop}
    row.parse_snapshot = {**row.parse_snapshot, "distance": dist}
    await db_session.execute(text("UPDATE row_stages SET fingerprint = 'older-rules' WHERE row_id = :r AND stage = 'compute'"), {"r": draft_id})
    await db_session.commit()


@pytest.mark.parametrize("seq,slot", [("GM", "a6"), ("CM", "m3")])
async def test_a_typed_zero_recomputed_once_by_an_older_version_is_written_as_is(client, db_session, seq, slot):
    """舊版重算一次後，快照不再記那一格上次算出的值，只剩「保留人填的值」：升級後直接確認，寫入的還是人填的 0。"""
    w, d = await _typed(client, db_session, seq, 0, 0, slot)
    assert (await _compute(client, w.ws_id)).status_code == 200
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]), populate_existing=True)
    applied = {k: v for k, v in row.parse_snapshot["distance"]["applied"].items() if k != slot}
    await _old_snapshot(db_session, d["id"], drop=("acknowledged",), applied=applied)
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 200, r.text
    (written,) = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"]
    from ddm_v2.services.v2.wi_draft_service import slot_values

    assert sum(slot_values(written["cycle"]["slot_inputs"])[slot]) == 0


async def test_a_move_distance_that_can_no_longer_be_computed_stays_a_system_value(client, db_session):
    """M 算不出來時不清空，留著上次算的值：再算幾次都不能變成「人填的」而自動標成手動。"""
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [_cm(w, 33)])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    c = (await _drafts(client, w.ws_id))[d["id"]]["content"]
    await _put_zone(client, w, w.v_mid, None)
    await _edit(client, w, d["id"], a6={"reach_cm": 5})
    for n in range(3):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _status(client, w, d["id"]) is None, n
    assert c["distance_status"] == "confirmed"


async def test_a_typed_distance_over_the_threshold_keeps_manual(client, db_session):
    """算得出但超過門檻（要 IE 決定）、值是人填的：不取消「手動」。"""
    w, d = await _parsed_row(client, db_session, frm="v_low", to="v_mid")
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], a6={"reach_cm": 60}, distance_status="manual")
    await _put_zone(client, w, w.v_mid, w.z_low_id)
    for _ in range(3):
        row = (await _compute(client, w.ws_id)).json()["rows"][0]
        assert next(s for s in row["slots"] if s["slot"] == "a6")["reason"] == "a6_over_threshold"
        assert (row["distance_status"], _lengths((await _drafts(client, w.ws_id))[d["id"]])["a6"]) == ("manual", 60)


async def test_an_old_snapshot_without_a_status_asks_once_and_then_accepts(client, db_session):
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [{**w.gm(frm=w.v_low, to=w.v_loose), "distance_status": "manual"}])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], distance_status="manual")
    await _old_snapshot(db_session, d["id"], drop=("status", "cleared", "accepted", "acknowledged"))
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _status(client, w, d["id"]) is None
    await _edit(client, w, d["id"], distance_status="manual")
    for _ in range(2):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _status(client, w, d["id"]) == "manual"


def _slots_len(d: dict) -> dict[str, float]:
    from ddm_v2.services.v2.wi_draft_service import slot_values

    return {k: sum(v) for k, v in slot_values(d["content"]["cycle"]).items() if k in ("a3", "a6")}


def _lose(monkeypatch, stage: str, *, clip: bool = False) -> None:
    """處理紀錄只能追加、不能刪：要測「查不到紀錄」，就讓那個階段的事件一開始就沒寫進去（`clip`：太大，只剩欄位名）。"""
    from ddm_v2.services.v2 import row_records as rr

    record = rr.record

    async def without_event(session, **kw):
        await record(session, **kw)
        for o in list(session.new):
            if isinstance(o, RowEvent) and o.stage == stage and clip:
                o.changes = {"truncated": True, "keys": sorted(o.changes or {})}
            elif isinstance(o, RowEvent) and o.stage == stage:
                session.expunge(o)

    monkeypatch.setattr(rr, "record", without_event)


async def _old_manual(client, db_session, seq: str, parsed: float, *, seen: bool, status: str = "manual", **edit) -> tuple[World, dict, dict]:
    """PR #129 之前的草稿：系統算過、取消歸區後清成 0。`seen`：看過 0 才標狀態；False＝先標、後來才被清成 0。回傳系統算出的值。"""
    w = await World().build(db_session)
    content = _cm(w, parsed)
    if seq == "GM":
        content = w.gm(frm=w.v_low, to=w.v_mid)
        content["cycle"].update({s: {"reach_cm": parsed} for s in ("a0", "a3", "a6")})
    (d,) = await _add(client, w.ws_id, [content])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    want = _slots_len((await _drafts(client, w.ws_id))[d["id"]])
    if not seen:  # 舊版不看狀態就清成 0、也不取消狀態：清空時先拿掉，再照舊版的樣子放回去（不留編輯紀錄）
        await _edit(client, w, d["id"], distance_status=status)
        await _put_status(db_session, d["id"], None)
    await _put_zone(client, w, w.v_mid, None)
    assert (await _compute(client, w.ws_id)).status_code == 200
    if not seen:
        await _put_status(db_session, d["id"], status)
    else:
        await _edit(client, w, d["id"], distance_status=status, **edit)
    await _make_old(db_session, d["id"])
    return w, d, want


async def _put_status(db_session, draft_id, status: str | None) -> None:
    row = await db_session.get(WiDraftRow, uuid.UUID(draft_id), populate_existing=True)
    row.content = {**row.content, "distance_status": status}
    await db_session.commit()


async def _make_old(db_session, draft_id) -> None:
    row = await db_session.get(WiDraftRow, uuid.UUID(draft_id), populate_existing=True)
    dist = row.parse_snapshot["distance"]
    await _old_snapshot(db_session, draft_id, drop=("status", "cleared", "accepted", "acknowledged"), set_status="confirmed",
                        applied={k: v for k, v in dist["applied"].items() if k not in dist.get("cleared", [])})


async def _confirm(client, w):
    return await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})


OLD_ROWS = [pytest.mark.parametrize("seq", ["GM", "CM"]), pytest.mark.parametrize("parsed", [0, 99])]


def old_rows(f):
    for mark in OLD_ROWS:
        f = mark(f)
    return f


@old_rows
@pytest.mark.parametrize("status", ["manual", "not_applicable"])
@pytest.mark.parametrize("recomputed", [False, True], ids=["upgraded_directly", "recomputed_by_the_old_version"])
async def test_an_old_zero_a_person_saw_before_marking_is_written_as_is(client, db_session, seq, parsed, status, recomputed):
    """看過系統清成的 0 才標狀態＝認可：升級後歸區、直接「確認全部」，寫入的還是 0，不會悄悄換成系統值。"""
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w, d, want = await _old_manual(client, db_session, seq, parsed, seen=True, status=status)
    assert want["a6"] > 0
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    if recomputed:
        assert (await _compute(client, w.ws_id)).status_code == 200
        await _make_old(db_session, d["id"])
    r = await _confirm(client, w)
    assert r.status_code == 200, r.text
    (written,) = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"]
    assert (sum(slot_values(written["cycle"]["slot_inputs"])["a6"]), written["distance_status"]) == (0, status)


@old_rows
async def test_an_old_zero_emptied_after_marking_is_filled_again(client, db_session, seq, parsed):
    """先標「手動」、後來才被系統清成 0：人沒看過那個 0，由系統重新填。"""
    w, d, want = await _old_manual(client, db_session, seq, parsed, seen=False)
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    now = (await _drafts(client, w.ws_id))[d["id"]]
    assert (_slots_len(now), now["content"]["distance_status"]) == (want, "manual")


@old_rows
@pytest.mark.parametrize("lost", ["compute", "human_edit", "clipped"])
async def test_an_old_zero_without_records_blocks_once_instead_of_being_replaced_silently(client, db_session, monkeypatch, seq, parsed, lost):
    """查不到是先看過還是先標的：要把 0 換成系統值時取消「手動」並擋下一次，人看過再確認。"""
    _lose(monkeypatch, "human_edit" if lost == "clipped" else lost, clip=lost == "clipped")
    w, d, want = await _old_manual(client, db_session, seq, parsed, seen=True)
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    r = await _confirm(client, w)
    assert r.status_code == 409 and "distance_missing" in r.text
    assert (await _compute(client, w.ws_id)).status_code == 200
    now = (await _drafts(client, w.ws_id))[d["id"]]
    assert (_slots_len(now), now["content"]["distance_status"]) == (want, None)
    await _edit(client, w, d["id"], distance_status="manual")
    assert (await _confirm(client, w)).status_code == 200


@old_rows
async def test_an_old_typed_length_without_records_blocks_once_instead_of_being_replaced_silently(client, db_session, monkeypatch, seq, parsed):
    """人填的 30 沒有紀錄，看不出是人填的：要換成系統值時取消「手動」並擋下一次。"""
    _lose(monkeypatch, "human_edit")
    w, d, want = await _old_manual(client, db_session, seq, parsed, seen=True, a6={"reach_cm": 30})
    assert want["a6"] != 30
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    r = await _confirm(client, w)
    assert r.status_code == 409 and "distance_missing" in r.text
    assert (await _compute(client, w.ws_id)).status_code == 200
    now = (await _drafts(client, w.ws_id))[d["id"]]
    assert (_slots_len(now), now["content"]["distance_status"]) == (want, None)


async def test_an_old_row_whose_values_do_not_change_is_not_blocked(client, db_session, monkeypatch):
    """查不到紀錄，但系統值和現值一樣（含算出來就是 0 的 A3）：沒有東西被換掉，不取消「手動」。"""
    _lose(monkeypatch, "human_edit")
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid)])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert _lengths((await _drafts(client, w.ws_id))[d["id"]])["a3"] == 0
    await _edit(client, w, d["id"], distance_status="manual")
    await _make_old(db_session, d["id"])
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _status(client, w, d["id"]) == "manual"


async def test_an_old_move_distance_is_still_filled_by_the_system(client, db_session):
    """看過 0 才標「手動」只認可 A 格：CM 的移動距離（M）照舊由系統重新填。"""
    w = await World().build(db_session)
    await _put_zone(client, w, w.v_mid, None)
    (d,) = await _add(client, w.ws_id, [_cm(w, 0)])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], distance_status="manual")
    await _make_old(db_session, d["id"])
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    got = _a_and_m((await _drafts(client, w.ws_id))[d["id"]])
    assert got["a6"] == [0, 0] and sum(got["m3"]) > 0


async def test_only_edits_by_people_count_as_marking(client, db_session):
    """先標「手動」、後來才清成 0，之後別的階段也記了距離狀態：那不是人標的，0 仍由系統重新填。"""
    w, d, want = await _old_manual(client, db_session, "GM", 99, seen=False)
    db_session.add(RowEvent(worksheet_id=w.ws_id, row_id=uuid.UUID(d["id"]), stage="parse", outcome="done", actor="IEC141289",
                            changes={"distance_status": [None, "manual"]}))
    await db_session.commit()
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert _slots_len((await _drafts(client, w.ws_id))[d["id"]]) == want


def _a_and_m(d: dict) -> dict[str, list[float]]:
    from ddm_v2.services.v2.wi_draft_service import slot_values

    return {k: v for k, v in slot_values(d["content"]["cycle"]).items() if k in ("a0", "a3", "m3", "a6")}


def _zero(d: dict) -> bool:
    return not any(sum(v) for v in _a_and_m(d).values())


async def _pair(client, db_session, w, seq, parsed):
    """兩列一樣的草稿（各有距離）：第二列用來標「無距離」，第一列當對照。"""
    content = _cm(w, parsed)
    if seq == "GM":
        content = w.gm(frm=w.v_low, to=w.v_mid)
        content["cycle"].update({s: {"reach_cm": parsed} for s in ("a0", "a3", "a6")})
    other, d = await _add(client, w.ws_id, [content, content])
    await _as_parsed(db_session, [other, d])
    return other, d


@old_rows
@pytest.mark.parametrize("computed", [False, True])
async def test_marking_no_distance_sets_every_distance_to_zero(client, db_session, seq, parsed, computed):
    """標「此動作無距離」：A、M 的距離（含腳步）馬上是 0，之後怎麼算、換區都是 0；B 照舊。取消後由系統重算。"""
    w = await World().build(db_session)
    other, d = await _pair(client, db_session, w, seq, parsed)
    if computed:
        assert (await _compute(client, w.ws_id)).status_code == 200
    before = (await _drafts(client, w.ws_id))[d["id"]]
    await _edit(client, w, d["id"], distance_status="not_applicable")
    marked = (await _drafts(client, w.ws_id))[d["id"]]
    assert _zero(marked) and _a_and_m((await _drafts(client, w.ws_id))[other["id"]]) == _a_and_m(before), "只動標的那一列"
    ev = (await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{d['id']}/events")).json()["items"]
    edit = next(e for e in ev if e["stage"] == "human_edit")
    assert edit["changes"]["distance_status"][1] == "not_applicable"
    assert ("a6" in str(edit["changes"])) == (sum(_a_and_m(before)["a6"]) > 0), "清成 0 也寫進編輯紀錄"
    for zone in (None, w.z_mid_id, w.z_mid_id):
        await _put_zone(client, w, w.v_mid, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        now = (await _drafts(client, w.ws_id))[d["id"]]
        assert _zero(now) and now["content"]["distance_status"] == "not_applicable"
    both = await _drafts(client, w.ws_id)
    assert both[d["id"]]["content"]["cycle"]["b1"]["b_code"] == both[other["id"]]["content"]["cycle"]["b1"]["b_code"] == "b_bend"
    await _edit(client, w, d["id"], distance_status=None)
    assert "compute_stale" in await _issue_codes(client, w, d["id"]), "取消標記：等系統重算"
    assert (await _compute(client, w.ws_id)).status_code == 200
    now = await _drafts(client, w.ws_id)
    assert _a_and_m(now[d["id"]]) == _a_and_m(now[other["id"]]) and now[d["id"]]["content"]["distance_status"] == "confirmed"


async def _issue_codes(client, w, row_id) -> list[str]:
    items = (await client.get(f"/api/v2/worksheets/{w.ws_id}/work-rows")).json()["items"]
    return [i["code"] for r in items if r["id"] == row_id for i in r["issues"]]


@old_rows
@pytest.mark.parametrize("recompute", [False, True])
async def test_a_row_marked_before_the_ruling_is_zero_when_written(client, db_session, seq, parsed, recompute):
    """裁決前標的草稿留著舊距離：計算或寫入時清成 0。"""
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w = await World().build(db_session)
    other, d = await _pair(client, db_session, w, seq, parsed)
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _put_status(db_session, d["id"], "not_applicable")
    if recompute:
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert _zero((await _drafts(client, w.ws_id))[d["id"]])
    r = await _confirm(client, w)
    assert r.status_code == 200, r.text
    rows = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"]
    assert [sum(slot_values(x["cycle"]["slot_inputs"])["a6"]) for x in rows] == [44.7, 0]
    assert rows[1]["cycle"]["total_tmu"] < rows[0]["cycle"]["total_tmu"]


async def test_steps_go_to_zero_and_a_hand_turn_stays(client, db_session):
    w = await World().build(db_session)
    content = w.gm(frm=w.v_low, to=w.v_mid)
    content["cycle"]["a0"] = {"reach_cm": 30, "foot_cm": 60, "twist_deg": 90}
    (d,) = await _add(client, w.ws_id, [{**content, "distance_status": "not_applicable"}])
    a0 = (await _drafts(client, w.ws_id))[d["id"]]["content"]["cycle"]["a0"]
    assert (a0["reach_cm"], a0["foot_cm"], a0["twist_deg"]) == (0, 0, 90), "新增時就標著也一樣"


async def _save(client, w, rows, rev):
    r = await client.put(f"/api/v2/worksheets/{w.ws_id}", json={"base_revision": rev, "rows": rows})
    assert r.status_code == 200, r.text
    return (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()


@pytest.mark.parametrize("seq", ["GM", "CM"])
async def test_a_written_row_marked_no_distance_is_zero_after_saving(client, db_session, seq):
    """已寫入的列：標記並存檔＝距離 0、TMU 重算；沒碰到的舊列存檔時不回填，再次編輯才套用。"""
    from ddm_v2.models.v2.worksheet import WiRow
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w = await World().build(db_session)
    await _pair(client, db_session, w, seq, 99)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert (await _confirm(client, w)).status_code == 200
    sheet = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()

    def body(sheet, **second):
        keys = ("hand", "object_vocab_id", "from_vocab_id", "to_vocab_id", "component_vocab_id", "frequency", "wi_group", "level")
        out = [{**{k: r[k] for k in keys if k in r}, "id": r["wi_row_id"], "seq_no": i, "cycle": r["cycle"]["slot_inputs"]}
               for i, r in enumerate(sheet["rows"], 1)]
        out[1].update(second)
        return out

    def dist(row):
        return sum(sum(v) for k, v in slot_values(row["cycle"]["slot_inputs"]).items() if k in ("a0", "a3", "a6", "m3"))

    full = dist(sheet["rows"][1])
    assert full > 0
    # 舊列：直接在資料庫標（裁決前標的）→ 存檔沒碰它，不回填
    row = await db_session.get(WiRow, uuid.UUID(sheet["rows"][1]["wi_row_id"]))
    row.distance_status = "not_applicable"
    await db_session.commit()
    sheet = await _save(client, w, body(sheet), sheet["revision_no"])
    assert dist(sheet["rows"][1]) == full and sheet["rows"][1]["distance_status"] == "not_applicable"
    tmu = sheet["rows"][1]["cycle"]["total_tmu"]
    # 再次編輯（只改作業名稱）→ 套用
    sheet = await _save(client, w, body(sheet, wi_group="改過"), sheet["revision_no"])
    assert dist(sheet["rows"][1]) == 0 and sheet["rows"][1]["cycle"]["total_tmu"] < tmu
    assert dist(sheet["rows"][0]) > 0, "別的列不動"


@pytest.mark.parametrize("seq", ["GM", "CM"])
@pytest.mark.parametrize("path", ["compute_again", "edit_g_then_confirm"])
@pytest.mark.parametrize("typed", [None, 33])
async def test_the_zero_seen_under_no_distance_is_kept_when_marked_manual(client, db_session, seq, path, typed):
    """無距離改標「手動」：人看著 0（或自己填的值）標的，之後重算都不再換掉。"""
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w = await World().build(db_session)
    _other, d = await _pair(client, db_session, w, seq, 99)
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], distance_status="not_applicable")
    await _edit(client, w, d["id"], distance_status="manual", **({"a6": {"reach_cm": typed}} if typed else {}))
    want = typed or 0
    if path == "edit_g_then_confirm":
        c = (await _drafts(client, w.ws_id))[d["id"]]["content"]
        c["cycle"]["g2"] = {"g_code": "g_pick_collect"}
        assert (await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": c})).status_code == 200
    for _ in range(2 if path == "compute_again" else 0):
        assert (await _compute(client, w.ws_id)).status_code == 200
        now = (await _drafts(client, w.ws_id))[d["id"]]
        assert (_slots_len(now)["a6"], now["content"]["distance_status"]) == (want, "manual")
    r = await _confirm(client, w)
    assert r.status_code == 200, r.text
    rows = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"]
    assert (sum(slot_values(rows[1]["cycle"]["slot_inputs"])["a6"]), rows[1]["distance_status"]) == (want, "manual")


def _with_distance(content: dict, cm: float) -> dict:
    """A、M 的距離都設成 `cm` 的複本。"""
    c = dict(content["cycle"])
    for slot in ("a0", "a3", "a6"):
        if c.get(slot):
            c[slot] = {"reach_cm": cm}
    if c.get("m3"):
        c["m3"] = {"m_components": [{**m, "distance_cm": cm} for m in c["m3"]["m_components"]]}
    return {**content, "cycle": c}


@old_rows
@pytest.mark.parametrize("computed", [False, True])
@pytest.mark.parametrize("how", ["saved", "one_step", "added_marked"])
async def test_no_distance_turned_manual_is_written_as_zero(client, db_session, seq, parsed, computed, how):
    """無距離改「手動」後直接確認：寫入的 A、M 距離都是 0。解析值 0 或非 0、算過或沒算過、存兩次或一次改到手動、新增時就標著都一樣。"""
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w = await World().build(db_session)
    other, d = await _pair(client, db_session, w, seq, parsed)
    if how == "added_marked":
        content = (await _drafts(client, w.ws_id))[d["id"]]["content"]
        assert (await client.delete(f"/api/v2/worksheet-drafts/{d['id']}")).status_code == 204
        (d,) = await _add(client, w.ws_id, [{**content, "distance_status": "not_applicable"}])
    if computed:
        assert (await _compute(client, w.ws_id)).status_code == 200
    if how == "one_step":
        c = _with_distance((await _drafts(client, w.ws_id))[d["id"]]["content"], 0)
        r = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                               json={"content": {**c, "distance_status": "manual"}, "distances_seen": True})
        assert r.status_code == 200, r.text
    else:
        if how == "saved":
            await _edit(client, w, d["id"], distance_status="not_applicable")
        await _edit(client, w, d["id"], distance_status="manual")
    r = await _confirm(client, w)
    assert r.status_code == 200, r.text
    rows = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"]
    got = {x["distance_status"]: {k: sum(v) for k, v in slot_values(x["cycle"]["slot_inputs"]).items() if k in ("a0", "a3", "a6", "m3")} for x in rows}
    assert set(got["manual"].values()) == {0}, got
    assert got["confirmed"]["a6"] == 44.7, "對照列照算"


@pytest.mark.parametrize("seq", ["GM", "CM"])
@pytest.mark.parametrize("computed", [False, True])
async def test_cancelling_no_distance_puts_back_what_a_person_typed(client, db_session, seq, computed):
    """人填 A6=30 → 標無距離 → 取消：A6 回 30，之後重算也不換掉；其餘由系統算。"""
    w = await World().build(db_session)
    other, d = await _pair(client, db_session, w, seq, 99)
    if computed:
        assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], a6={"reach_cm": 30}, distance_status="manual")
    await _edit(client, w, d["id"], distance_status="not_applicable")
    marked = (await _drafts(client, w.ws_id))[d["id"]]
    assert _zero(marked) and sum(marked["parse_snapshot"]["no_distance"]["was"]["a6"]) == 30
    await _edit(client, w, d["id"], distance_status=None)
    assert await _kept(client, w, d["id"], "a6") == 30
    for _ in range(2):
        assert (await _compute(client, w.ws_id)).status_code == 200
        now = await _drafts(client, w.ws_id)
        mine, control = _a_and_m(now[d["id"]]), _a_and_m(now[other["id"]])
        assert sum(mine.pop("a6")) == 30 and sum(control.pop("a6")) == 44.7
        assert mine == control


# 操作順序的回歸表（三次審查中出過錯的）：數字＝改 A6，nd＝標無距離，off＝取消，manual＝改標手動，0m＝沒存過無距離、一次改成手動 0，calc＝計算。
# 最後直接確認；want＝寫入的 A6，sys＝系統算的值（其他距離格跟著系統），None＝整列都是 0
SYS = 44.7
SEQUENCES = [
    ("nd manual", 0), ("nd manual calc", 0), ("calc nd manual", 0), ("0m", 0), ("calc 0m", 0), ("nd calc manual calc", 0),
    ("nd off", SYS), ("calc nd off", SYS), ("30 nd off", 30), ("calc 30 nd off calc", 30), ("30 nd calc off", 30), ("calc 30 nd manual off", 30),
    ("calc 30 nd manual 40 0 nd off", 0), ("calc 30 nd manual 40 nd off", 40), ("calc 30 nd manual 40 off", 40),
    ("nd off manual", 0), ("calc nd off manual", 0), ("calc nd off manual calc", 0), ("calc 30 nd off manual", 30), ("nd off calc manual", SYS),
    ("nd manual 40", 40), ("calc nd manual 40 calc", 40), ("nd manual off", SYS), ("manual", SYS),
]


@old_rows
@pytest.mark.parametrize("steps,want", SEQUENCES, ids=lambda v: str(v))
async def test_the_distance_after_a_sequence_of_marks(client, db_session, seq, parsed, steps, want):
    """人填過或看著認可的值不會被換掉；其餘由系統算。最後畫面上的值＝寫入的值（`manual`：從沒算過就標手動的列維持原規則，由系統填）。"""
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w = await World().build(db_session)
    _other, d = await _pair(client, db_session, w, seq, parsed)
    for step in steps.split():
        if step == "calc":
            assert (await _compute(client, w.ws_id)).status_code == 200
        elif step == "0m":
            c = _with_distance((await _drafts(client, w.ws_id))[d["id"]]["content"], 0)
            r = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": {**c, "distance_status": "manual"}, "distances_seen": True})
            assert r.status_code == 200, r.text
        elif step.isdigit():
            await _edit(client, w, d["id"], a6={"reach_cm": int(step)}, distance_status="manual")
        else:
            await _edit(client, w, d["id"], distance_status={"nd": "not_applicable", "off": None, "manual": "manual"}[step])
    r = await _confirm(client, w)
    assert r.status_code == 200, r.text
    row = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"][1]
    got = {k: sum(v) for k, v in slot_values(row["cycle"]["slot_inputs"]).items() if k in ("a0", "a3", "a6", "m3")}
    assert got["a6"] == want, got
    if want == 0 and "40" not in steps:
        assert set(got.values()) == {0}, got


# 已寫入的列，每步存一次檔，照畫面的做法送 `cleared_distance`：nd／manual／off＝改狀態（off 把讀回的值放回去），數字＝填 A6，
# 45nd／45ndm＝填 45 又標無距離（再改手動）、一次存檔，g＝改 G 的重複次數，f＝改次數
WRITTEN = [
    ("30 nd", 0, 30), ("30 nd off", 30, None), ("30 nd f g off", 30, None), ("30 nd manual", 0, 30), ("30 nd manual off", 30, None),
    ("30 nd manual 45 off", 45, None), ("30 nd manual 45 nd", 0, 45), ("30 nd manual 45 0 nd", 0, None), ("30 0 nd", 0, None),
    ("30 nd off 45 nd off", 45, None), ("30 nd clone", 0, 30), ("30 nd clone off", 30, None), ("30 nd clone f clone off", 30, None),
    ("30 45nd", 0, 45), ("30 45nd off", 45, None), ("30 45ndm", 0, 45), ("30 45ndm off", 45, None), ("30 nd 45nd clone off", 45, None),
    ("30 nd off nd", 0, 30), ("30 nd off 0 nd", 0, None),
]


@pytest.mark.parametrize("seq", ["GM", "CM"])
@pytest.mark.parametrize("start", ["written", "draft"])
@pytest.mark.parametrize("steps,a6,was", WRITTEN, ids=lambda v: str(v))
async def test_a_written_row_tells_what_the_mark_cleared(client, db_session, seq, start, steps, a6, was):
    """每一步都存檔、重新讀取：`cleared_distance` 是最近一次標記前、現在仍是 0 的距離；在草稿就標好再寫入的也一樣。"""
    from ddm_v2.services.v2.no_distance import put_back, zero_distances
    from ddm_v2.services.v2.wi_draft_service import slot_values

    w = await World().build(db_session)
    _other, d = await _pair(client, db_session, w, seq, 20)
    todo = steps.split()
    if start == "draft":  # 第一次標記以前（含）都在草稿做
        while todo:
            if "45nd" in todo[0]:
                break
            x = todo.pop(0)
            await _edit(client, w, d["id"], **({"a6": {"reach_cm": int(x)}, "distance_status": "manual"} if x.isdigit() else {"distance_status": "not_applicable"}))
            if x == "nd":
                break
    else:
        await _edit(client, w, d["id"], distance_status="manual")
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert (await _confirm(client, w)).status_code == 200
    ws_id = w.ws_id

    async def read():
        return (await client.get(f"/api/v2/worksheets/{ws_id}")).json()

    sheet = await read()
    keys = ("hand", "object_vocab_id", "from_vocab_id", "to_vocab_id", "component_vocab_id", "frequency", "wi_group", "level")
    for x in todo:
        if x == "clone":
            r = await client.post(f"/api/v2/worksheets/{ws_id}/clone", json={})
            assert r.status_code in (200, 201), r.text
            ws_id = r.json()["new_worksheet_id"]
            sheet = await read()
            continue
        rows = [{**{k: r[k] for k in keys if k in r}, "id": r["wi_row_id"], "seq_no": i, "cycle": r["cycle"]["slot_inputs"]} for i, r in enumerate(sheet["rows"], 1)]
        mine, cyc = rows[1], dict(rows[1]["cycle"])
        gone = dict(sheet["rows"][1]["cleared_distance"] or {})
        if x.isdigit():
            cyc["a6"] = {**(cyc["a6"] or {}), "reach_cm": int(x), "foot_cm": 0}
            gone.pop("a6", None)
        elif x == "g":
            cyc["g2"] = {**cyc["g2"], "repeat_count": 3}
        elif x == "f":
            mine["frequency"] = 4
        else:
            if x == "off":
                cyc = put_back(cyc, gone)
            elif x.startswith("45"):
                cyc["a6"] = {**cyc["a6"], "reach_cm": 45}
            if "nd" in x:
                gone |= {k: v for k, v in slot_values(cyc).items() if k in ("a0", "a3", "a6", "m3") and any(v)}
                cyc = zero_distances(cyc)
            mine["distance_status"] = {"nd": "not_applicable", "45nd": "not_applicable", "off": None}.get(x, "manual")
        mine["cycle"] = cyc
        if (mine["distance_status"] if "distance_status" in mine else sheet["rows"][1]["distance_status"]) in ("not_applicable", "manual"):
            mine["cleared_distance"] = gone or None
        r = await client.put(f"/api/v2/worksheets/{ws_id}", json={"base_revision": sheet["revision_no"], "rows": rows})
        assert r.status_code == 200, r.text
        sheet = await read()
        assert r.json()["rows"][1]["cleared_distance"] == sheet["rows"][1]["cleared_distance"], "存檔回應與重讀一致"
    row = sheet["rows"][1]
    assert sum(slot_values(row["cycle"]["slot_inputs"])["a6"]) == a6
    assert sum((row["cleared_distance"] or {}).get("a6") or [0]) == (was or 0), row["cleared_distance"]
    if "g" in todo:
        assert row["cycle"]["slot_inputs"]["g2"]["repeat_count"] == 3 and row["frequency"] == 4
    assert sheet["rows"][0]["cleared_distance"] is None


async def test_a_client_that_does_not_send_what_was_cleared(client, db_session):
    """沒送 `cleared_distance` 的舊用戶端：不猜。沒動到的列沿用上次的紀錄；動過的當成沒有紀錄（維持 0）；後端自己清的照記。壞的值整份擋下。"""
    w = await World().build(db_session)
    await _pair(client, db_session, w, "GM", 20)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert (await _confirm(client, w)).status_code == 200
    sheet = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()
    keys = ("hand", "object_vocab_id", "from_vocab_id", "to_vocab_id", "component_vocab_id", "frequency", "wi_group", "level")

    def body(a6=None, **over):
        out = [{**{k: r[k] for k in keys if k in r}, "id": r["wi_row_id"], "seq_no": i, "cycle": dict(r["cycle"]["slot_inputs"])} for i, r in enumerate(sheet["rows"], 1)]
        if a6 is not None:
            out[1]["cycle"]["a6"] = {"reach_cm": a6}
        return [out[0], {**out[1], **over}]

    def was():
        return (sheet["rows"][1]["cleared_distance"] or {}).get("a6")

    sheet = await _save(client, w, body(30, distance_status="not_applicable"), sheet["revision_no"])
    assert was() == [30, 0], "後端清的：記下當時的值"
    sheet = await _save(client, w, body(), sheet["revision_no"])
    assert was() == [30, 0], "這一列沒動"
    for bad in ({"a6": [30]}, {"a6": [-1, 0]}, {"b1": [1, 0]}, {"m3": ["x"]}, {"a6": [1e9, 0]}):
        r = await client.put(f"/api/v2/worksheets/{w.ws_id}", json={"base_revision": sheet["revision_no"], "rows": body(cleared_distance=bad)})
        assert r.status_code == 422, bad
    sheet = await _save(client, w, body(cleared_distance={"a6": [45, 0], "m3": [9]}), sheet["revision_no"])
    assert sheet["rows"][1]["cleared_distance"] == {"a6": [45, 0]}, "送來的為準；這一列沒有的格位不記"
    sheet = await _save(client, w, body(frequency=3), sheet["revision_no"])
    assert was() is None, "動過又沒說：當成不知道"


@old_rows
async def test_clearing_an_old_marked_draft_records_what_it_was(client, db_session, seq, parsed):
    """計算時補清裁決前標的草稿：紀錄有清掉的值，草稿上也留著給人看。"""
    w = await World().build(db_session)
    _other, d = await _pair(client, db_session, w, seq, parsed)
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _put_status(db_session, d["id"], "not_applicable")
    assert (await _compute(client, w.ws_id)).status_code == 200
    ev = (await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{d['id']}/events")).json()["items"]
    (old, new), = [e["changes"]["cycle.a6"] for e in ev if "cycle.a6" in (e["changes"] or {}) and not e["changes"]["cycle.a6"][1].get("reach_cm")
                   and (e["changes"]["cycle.a6"][0] or {}).get("reach_cm")]
    assert (old["reach_cm"], new["reach_cm"]) == (44.7, 0)
    assert sum((await _drafts(client, w.ws_id))[d["id"]]["parse_snapshot"]["no_distance"]["was"]["a6"]) == 44.7


async def test_a_clipped_record_is_not_replaced_by_an_older_one(client, db_session, monkeypatch):
    """最後一次標狀態的紀錄太大、只剩欄位名：當成查不到，不拿更早那次標的來判斷。"""
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid)])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], distance_status="manual")
    await _put_zone(client, w, w.v_mid, None)
    assert (await _compute(client, w.ws_id)).status_code == 200
    _lose(monkeypatch, "human_edit", clip=True)
    await _edit(client, w, d["id"], distance_status="manual")
    await _make_old(db_session, d["id"])
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    r = await _confirm(client, w)
    assert r.status_code == 409 and "distance_missing" in r.text


async def test_old_records_are_read_per_row_and_in_one_query(client, db_session):
    """一列看過才標、一列先標後清：各看各的紀錄；查詢次數不隨列數增加。"""
    from sqlalchemy import event

    w = await World().build(db_session)
    content = w.gm(frm=w.v_low, to=w.v_mid)
    rows = [r["id"] for r in await _add(client, w.ws_id, [content] * 4)]
    await _as_parsed(db_session, [{"id": r} for r in rows])
    assert (await _compute(client, w.ws_id)).status_code == 200
    for r in rows[1::2]:
        await _edit(client, w, r, distance_status="manual")
    await _put_zone(client, w, w.v_mid, None)
    assert (await _compute(client, w.ws_id)).status_code == 200
    for r in rows[::2]:
        await _edit(client, w, r, distance_status="manual")
    for r in rows[1::2]:
        row = await db_session.get(WiDraftRow, uuid.UUID(r), populate_existing=True)
        row.content = {**row.content, "distance_status": "manual"}
    await db_session.commit()
    for r in rows:
        await _make_old(db_session, r)
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    seen: list[str] = []
    bind = db_session.get_bind()
    event.listen(getattr(bind, "sync_engine", bind), "before_cursor_execute", lambda *a: seen.append(a[2]))
    assert (await _compute(client, w.ws_id)).status_code == 200
    now = await _drafts(client, w.ws_id)
    assert [_lengths(now[r])["a6"] > 0 for r in rows] == [False, True, False, True]
    assert sum("FROM row_events" in q for q in seen) <= 2


@pytest.mark.parametrize("then", ["zone", "accept", "typed"])
@pytest.mark.parametrize("records", [True, False])
async def test_a_distance_emptied_before_the_snapshot_recorded_it_is_asked_once(client, db_session, monkeypatch, then, records):
    """PR #129 之前的快照、升級時還算不出來：看過 0 才標的照樣認可；查不到紀錄的取消「手動」一次，再標一次就認可。"""
    typed = {"a3": {"reach_cm": 5}, "a6": {"reach_cm": 5}} if then == "typed" else {}
    if not records:
        _lose(monkeypatch, "compute")
    w, d, want = await _old_manual(client, db_session, "GM", 99, seen=True, **typed)
    assert (await _compute(client, w.ws_id)).status_code == 200
    if then == "typed":  # 人填的值不受影響
        assert await _status(client, w, d["id"]) == "manual" and _lengths((await _drafts(client, w.ws_id))[d["id"]]) == {"a3": 5, "a6": 5}
        return
    assert await _status(client, w, d["id"]) == ("manual" if records else None)
    if then == "accept" and not records:
        await _edit(client, w, d["id"], distance_status="manual")
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _status(client, w, d["id"]) == "manual"
    await _put_zone(client, w, w.v_mid, w.z_mid_id)
    for _ in range(2):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert _lengths((await _drafts(client, w.ws_id))[d["id"]]) == (want if then == "zone" and not records else {"a3": 0, "a6": 0})


async def test_an_old_estimate_that_was_never_emptied_is_not_taken_as_emptied(client, db_session):
    """舊快照、還算不出來、格位仍是解析的估計值（不是 0）：不是系統清的，重算不把它清掉。"""
    w, d = await _parsed_row(client, db_session, frm="v_low", to="v_loose")
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _old_snapshot(db_session, d["id"], drop=("status", "cleared", "accepted", "acknowledged"))
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert _lengths((await _drafts(client, w.ws_id))[d["id"]])["a6"] == 99


async def test_no_distance_is_never_cancelled(client, db_session):
    w, d = await _parsed_row(client, db_session, frm="v_low", to="v_mid", obj="v_obj")
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _edit(client, w, d["id"], distance_status="not_applicable")
    await _put_zone(client, w, w.v_mid, None)
    for _ in range(2):
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _status(client, w, d["id"]) == "not_applicable"
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 200, r.text


async def test_a_draft_left_manual_with_an_emptied_distance_by_an_older_version_is_checked_again(client, db_session):
    """舊版重算後停在「手動」＋系統清的 0：計算規則版本不同，確認時自動重算、取消狀態並擋下。"""
    w, d = await _parsed_row(client, db_session, frm="v_low", to="v_mid", obj="v_obj")
    assert (await _compute(client, w.ws_id)).status_code == 200
    await _put_zone(client, w, w.v_mid, w.z_low_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]), populate_existing=True)
    row.content = {**row.content, "distance_status": "manual"}
    row.parse_snapshot = {**row.parse_snapshot, "distance": {**row.parse_snapshot["distance"], "status": "manual", "set_status": "confirmed"}}
    await db_session.execute(text("UPDATE row_stages SET fingerprint = 'older-rules' WHERE row_id = :r AND stage = 'compute'"), {"r": d["id"]})
    await db_session.commit()
    await _confirm_only_blocks(client, w.ws_id, d["id"])


async def _b_row(client, db_session, seq: str, slot: str, parsed: str, *, low: bool) -> tuple[World, dict]:
    """解析出 `parsed` 的列，`slot` 看的那一端在低處（彎腰）或中間；已算過一次。"""
    w = await World().build(db_session)
    w.end = w.v_low if slot == "b1" else w.v_loose  # 之後會換高度的那一端
    content = w.gm(frm=w.v_mid, to=w.end) if slot == "b4" else w.gm(frm=w.end, to=w.v_mid) if seq == "GM" else _cm(w, 33)
    content["cycle"][slot] = {"b_code": parsed}
    await _put_zone(client, w, w.end, w.z_low_id if low else w.z_mid_id)
    (d,) = await _add(client, w.ws_id, [content])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    return w, d


async def _b(client, w, draft_id, slot) -> str:
    return (await _drafts(client, w.ws_id))[draft_id]["content"]["cycle"][slot]["b_code"]


async def _set_b(client, w, draft_id, slot, code) -> None:
    c = (await _drafts(client, w.ws_id))[draft_id]["content"]
    c["cycle"][slot] = {"b_code": code}
    r = await client.patch(f"/api/v2/worksheet-drafts/{draft_id}", json={"content": c})
    assert r.status_code == 200, r.text


B_SLOTS = pytest.mark.parametrize("seq,slot", [("GM", "b1"), ("GM", "b4"), ("CM", "b1")])


@B_SLOTS
@pytest.mark.parametrize("parsed,low,system,human", [
    ("b_none", True, "b_bend", "b_none"), ("b_bend", False, "b_none", "b_bend"), ("b_none", False, "b_none", "b_bend"),
    ("b_none", True, "b_bend", "b_eye"), ("b_eye", True, "b_bend", "b_eye"),
])
async def test_a_body_motion_chosen_by_a_person_is_never_taken_back(client, db_session, seq, slot, parsed, low, system, human):
    """人改過的 B（剛好等於解析值也是）：重算幾次、高度再怎麼變都保留。"""
    w, d = await _b_row(client, db_session, seq, slot, parsed, low=low)
    assert await _b(client, w, d["id"], slot) == system
    await _set_b(client, w, d["id"], slot, human)
    low_id, mid_id = w.z_low_id, w.z_mid_id
    for zone in (None, None, None, mid_id, mid_id, low_id, low_id, "unplaced", "unplaced", low_id, mid_id):
        if zone is not None:
            await _put_zone(client, w, w.end, None if zone == "unplaced" else zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _b(client, w, d["id"], slot) == human, zone


@B_SLOTS
async def test_a_body_motion_filled_by_the_system_follows_the_height(client, db_session, seq, slot):
    w, d = await _b_row(client, db_session, seq, slot, "b_none", low=True)
    # 中途算不出高度：留著上次的值，之後仍是系統給的
    for zone, want in ((w.z_low_id, "b_bend"), (w.z_mid_id, "b_none"), (w.z_mid_id, "b_none"), (w.z_low_id, "b_bend"),
                       (None, "b_bend"), (None, "b_bend"), (w.z_mid_id, "b_none"), (w.z_low_id, "b_bend")):
        await _put_zone(client, w, w.end, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _b(client, w, d["id"], slot) == want, zone


@B_SLOTS
@pytest.mark.parametrize("moved", [False, True], ids=["same_height", "height_changed_and_back"])
async def test_a_body_motion_recomputed_once_by_an_older_version_is_written_as_is(client, db_session, seq, slot, moved):
    """舊版重算一次後，快照只剩「有建議、沒寫入」，或（當時高度不需要彎腰）連這個都沒有：升級後直接確認，寫入的還是人選的。"""
    w, d = await _b_row(client, db_session, seq, slot, "b_none", low=True)
    await _set_b(client, w, d["id"], slot, "b_none")
    if slot == "b4":  # 放到低處時 A3 超過門檻，要人填距離才能確認；與 B 無關
        await _edit(client, w, d["id"], a6={"reach_cm": 5}, distance_status="manual")
    if moved:
        await _put_zone(client, w, w.end, w.z_mid_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]), populate_existing=True)
    applied = {k: v for k, v in row.parse_snapshot["distance"]["applied"].items() if k != slot}
    await _old_snapshot(db_session, d["id"], drop=("status", "cleared", "accepted", "acknowledged"), applied=applied)
    await _put_zone(client, w, w.end, w.z_low_id)
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 200, r.text
    (written,) = (await client.get(f"/api/v2/worksheets/{w.ws_id}")).json()["rows"]
    assert written["cycle"]["slot_inputs"][slot]["b_code"] == "b_none"


@B_SLOTS
@pytest.mark.parametrize("edited", [False, True], ids=["untouched", "only_frequency"])
async def test_an_old_snapshot_without_a_human_body_motion_still_follows_the_height(client, db_session, seq, slot, edited):
    """舊快照、沒有人改過 B（只改次數不算）：高度改變後照樣更新。"""
    w, d = await _b_row(client, db_session, seq, slot, "b_none", low=False)
    if edited:
        await _edit(client, w, d["id"], frequency=2)
        assert (await _compute(client, w.ws_id)).status_code == 200
    await _old_snapshot(db_session, d["id"], drop=("status", "cleared", "accepted", "acknowledged"))
    await _put_zone(client, w, w.end, w.z_low_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _b(client, w, d["id"], slot) == "b_bend"


@B_SLOTS
async def test_a_body_motion_put_back_to_the_parsed_one_is_a_choice(client, db_session, seq, slot):
    """人改成別的、算過、再改回解析值：還是人選的。改回系統上次給的值也一樣。"""
    w, d = await _b_row(client, db_session, seq, slot, "b_none", low=False)
    for code, zone in (("b_eye", w.z_mid_id), ("b_none", w.z_low_id), ("b_none", w.z_low_id)):
        await _set_b(client, w, d["id"], slot, code)
        await _put_zone(client, w, w.end, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _b(client, w, d["id"], slot) == code
    w, d = await _b_row(client, db_session, seq, slot, "b_none", low=True)
    for code, zone in (("b_eye", w.z_low_id), ("b_bend", w.z_mid_id), ("b_bend", w.z_mid_id)):
        await _set_b(client, w, d["id"], slot, code)
        await _put_zone(client, w, w.end, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _b(client, w, d["id"], slot) == code


@pytest.mark.parametrize("seq,slot", [("GM", "a0"), ("GM", "a3"), ("GM", "a6"), ("CM", "m3")])
async def test_a_distance_put_back_to_the_parsed_one_is_a_choice(client, db_session, seq, slot):
    w = await World().build(db_session)
    content = _cm(w, 33)
    if seq == "GM":
        content = w.gm(frm=w.v_low, to=w.v_mid)
        content["cycle"].update({s: {"reach_cm": 33} for s in ("a0", "a3", "a6")})
    (d,) = await _add(client, w.ws_id, [content])
    await _as_parsed(db_session, [d])
    for value in (5, 33):
        c = (await _drafts(client, w.ws_id))[d["id"]]["content"]
        if slot == "m3":
            c["cycle"]["m3"]["m_components"][0]["distance_cm"] = value
        else:
            c["cycle"][slot] = {"reach_cm": value}
        await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": c})
        for _ in range(2):
            assert (await _compute(client, w.ws_id)).status_code == 200
            assert await _kept(client, w, d["id"], slot) == value


async def test_a_move_distance_from_an_older_snapshot_is_recomputed(client, db_session):
    """系統算過 M、一度沒歸區（舊快照不再記那一格），改歸同一區：更新成 0，不可當成人填的停在舊值。"""
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [_cm(w, 33)])
    await _as_parsed(db_session, [d])
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _kept(client, w, d["id"], "m3") == 72.8
    await _put_zone(client, w, w.v_mid, None)
    assert (await _compute(client, w.ws_id)).status_code == 200
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]), populate_existing=True)
    dist = row.parse_snapshot["distance"]
    await _old_snapshot(db_session, d["id"], drop=("status", "cleared", "accepted", "acknowledged"),
                        applied={k: v for k, v in dist["applied"].items() if k != "m3"},
                        slots=[{**x, "status": "kept_manual"} if x["slot"] == "m3" else x for x in dist["slots"]])
    await _put_zone(client, w, w.v_mid, w.z_low_id)
    assert (await _compute(client, w.ws_id)).status_code == 200
    assert await _kept(client, w, d["id"], "m3") == 0


async def test_a_distance_given_when_the_draft_was_added_by_hand_is_kept(client, db_session):
    """手動新增的草稿沒有編輯紀錄：建立時就帶的值是人填的。"""
    w = await World().build(db_session)
    content = w.gm(frm=w.v_low, to=w.v_mid, b1="b_eye")
    content["cycle"].update({"a0": {"reach_cm": 7}, "a3": {"reach_cm": 0}, "a6": {"reach_cm": 7}})
    (d,) = await _add(client, w.ws_id, [content])
    for zone in (w.z_mid_id, None, w.z_mid_id):
        await _put_zone(client, w, w.v_mid, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        got = {s: await _kept(client, w, d["id"], s) for s in ("a0", "a6")}
        assert (got, await _b(client, w, d["id"], "b1")) == ({"a0": 7, "a6": 7}, "b_eye")


async def test_only_edits_of_that_slot_in_that_row_make_it_a_persons_value(client, db_session):
    """不改 A、M、B 的動作（次數、敘述、略過、標無距離再取消、同樣的值換個寫法）與別列的編輯，都不算人填過距離；
    紀錄太大只剩欄位名（`keys`）時當成改過；不是人工編輯的事件不算。編輯紀錄一次查完，不隨列數增加。"""
    from sqlalchemy import event

    from ddm_v2.services.v2 import row_records as rr

    w = await World().build(db_session)
    rows = await _add(client, w.ws_id, [w.gm(frm=w.v_mid, to=w.v_mid) for _ in range(6)])
    await _as_parsed(db_session, rows)
    plain, same, other, keys, compute, human = (r["id"] for r in rows)
    await _edit(client, w, plain, frequency=3, narrative="改過敘述")
    await _edit(client, w, plain, distance_status="not_applicable")
    await _edit(client, w, plain, distance_status=None)  # 標無距離時 A、M 不動；取消後由系統重填
    for row_id, stage, changes in ((same, "human_edit", {"cycle.a0": [{"reach_cm": 99}, {"reach_cm": 99, "foot_cm": 0}]}),
                                   (keys, "human_edit", {"truncated": True, "keys": ["cycle.a0", "cycle.b1"]}),
                                   (compute, "compute", {"cycle.a0": [None, {"reach_cm": 99}], "cycle.b1": [None, {"b_code": "b_none"}]})):
        db_session.add(RowEvent(row_id=uuid.UUID(row_id), worksheet_id=w.ws_id, stage=stage, outcome="done", actor=rr.SYSTEM, changes=changes, detail={}))
    await db_session.commit()
    await _set_b(client, w, human, "b1", "b_eye")
    await _set_b(client, w, human, "b1", "b_none")
    await _put_zone(client, w, w.v_mid, w.z_low_id)
    seen: list[str] = []
    bind = db_session.get_bind()
    event.listen(getattr(bind, "sync_engine", bind), "before_cursor_execute", lambda *a: seen.append(a[2]))
    assert (await _compute(client, w.ws_id)).status_code == 200
    got = {i: (await _b(client, w, i, "b1"), await _kept(client, w, i, "a0") == 99) for i in (plain, same, other, keys, compute, human)}
    assert got == {plain: ("b_bend", False), same: ("b_bend", False), other: ("b_bend", False), compute: ("b_bend", False),
                   keys: ("b_none", True), human: ("b_none", False)}
    assert sum("row_events" in q and q.lstrip().upper().startswith("SELECT") for q in seen) <= 1


@pytest.mark.parametrize("seq,slot", [("GM", "a6"), ("CM", "m3")])
async def test_a_typed_zero_from_an_older_snapshot_survives_a_time_it_cannot_be_computed(client, db_session, seq, slot):
    """舊快照標「保留人填的值」的 0：中間有一次算不出來，之後又算得出來，還是人填的。"""
    w, d = await _typed(client, db_session, seq, 0, 0, slot)
    assert (await _compute(client, w.ws_id)).status_code == 200
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]), populate_existing=True)
    applied = {k: v for k, v in row.parse_snapshot["distance"]["applied"].items() if k != slot}
    await _old_snapshot(db_session, d["id"], drop=("acknowledged"), applied=applied)
    for zone in (None, None, w.z_mid_id, w.z_mid_id):
        await _put_zone(client, w, w.v_mid, zone)
        assert (await _compute(client, w.ws_id)).status_code == 200
        assert await _kept(client, w, d["id"], slot) == 0, zone


async def _confirm_only_blocks(client, ws_id, *draft_ids):
    r = await client.post(f"/api/v2/worksheets/{ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 409, r.text
    rows = r.json()["error"]["detail"]["rows"]
    assert {x["row_id"]: x["codes"] for x in rows} == {i: ["distance_missing"] for i in draft_ids}
    assert {d["status"] for d in (await _drafts(client, ws_id)).values()} == {"pending"}, "整筆不做"


async def test_empty_draft_ids_is_rejected(client, db_session):
    w = await World().build(db_session)
    assert (await _compute(client, w.ws_id, draft_ids=[])).status_code == 422
