"""ADR-043 D1–D3：物件三類、角色與物件分開、治具區座標、區域類型檢查、改類別、預設治具（真 DB＋真 app）。

鎖住的事：
- 零件當 GM 目標物用自己的拿料區；當到哪裡、從哪裡，或 CM 的目標物 → 治具區中心（`fixture_for_part`）。
- 只有一個治具區就用它；多個時用工時表的預設治具，沒指定 → 需 IE 裁決（`fixture_ambiguous`）；沒有治具區 → 算不出來。
- 兩端都是產品上的零件 → A3 需 IE 裁決（`same_fixture_endpoints`），不算 0。到哪裡＝手 → 需 IE 裁決（`to_hand`）。
- 零件只當到哪裡時不要求自己歸區（`object_not_zoned` 不擋）；步驟 3 清單 `needs_zone`。
- 歸區：零件只能拿料區、工具只能工具區、手不歸區（422 ZONE_KIND_MISMATCH）；沒動的既有不符歸區不擋存檔。
- 預設治具端點：須是釘住版本的治具區（422 FIXTURE_ZONE_INVALID）；改了之後草稿判計算過期。
- 改類別：候選 analyst 可改；正式詞彙限 approver（analyst 403）；有不符的歸區 → 409，帶 clear_conflicting_zones 才清。
- 解析連詞彙不分類別：到哪裡的文字對到既有零件就用它；目標物的文字對到地點 → 不連、記 kind_mismatch。
"""
from __future__ import annotations

import uuid

import pytest
from _layout_builders import assign, make_layout
from sqlalchemy import select
from test_draft_distances import _add, _compute, _viewer

from ddm_v2.models.v2.vocab import WorkVocabItem

pytestmark = pytest.mark.integration


class Station:
    """一個 SKU：拿料區、工具區、一或兩個治具區；零件、地點、工具、手各一。"""

    async def build(self, db_session, *, fixtures: int = 1):
        from ddm_v2.models.v2.org import Product, Site, Sku
        from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
        from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
        from ddm_v2.services.v2.rule_set_service import get_active_rule_set

        site = Site(id=uuid.uuid4(), external_code=f"OC-{uuid.uuid4().hex[:6]}", name_zh="OC")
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
        self.pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status="draft", created_by="IEC141289")
        ws = MostWorksheet(id=uuid.uuid4(), process_version_id=self.pv.id, status="draft", default_rule_set_id=rs.id,
                           modeling_policy_version_id=MODELING_FACTORY_V1_ID, level_policy_version_id=LEVEL_FACTORY_V1_ID,
                           revision_no=1)
        db_session.add_all([self.pv, ws])
        await db_session.flush()
        zones = [("PICK", "pick", (30, 20, 90)), ("TOOL", "tool", (-30, 20, 100)), ("FIX", "fixture", (0, 40, 90))]
        if fixtures == 2:
            zones.append(("FIX2", "fixture", (0, 60, 90)))
        layout, zs = await make_layout(db_session, sku.id, zones, commit=False)
        self.layout_id, self.zones = layout.id, {k: z.id for k, z in zs.items()}

        def vocab(kind, name):
            return WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=f"{name}{uuid.uuid4().hex[:4]}")

        self.part, self.part2 = vocab("part", "滑軌"), vocab("part", "背板")
        self.place, self.tool, self.hand = vocab("place", "料盒"), vocab("tool", "起子"), vocab("hand", "左手")
        db_session.add_all([self.part, self.part2, self.place, self.tool, self.hand])
        await db_session.flush()
        ws.layout_version_id = layout.id
        for v, z in ((self.part, "PICK"), (self.part2, "PICK"), (self.place, "PICK"), (self.tool, "TOOL")):
            assign(db_session, layout.id, v.id, self.zones[z])
        await db_session.commit()
        self.ws_id, self.sku_id = ws.id, sku.id
        return self

    def gm(self, *, frm=None, obj=None, to=None) -> dict:
        return {"hand": "RH", "frequency": 1, "narrative": "n",
                "object_vocab_id": str(obj.id) if obj else None, "from_vocab_id": str(frm.id) if frm else None,
                "to_vocab_id": str(to.id) if to else None,
                "cycle": {"seq": "GM", "rule_set_code": self.rs_code, "a0": {"reach_cm": 0}, "b1": {"b_code": "b_none"},
                          "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 0}, "b4": {"b_code": "b_none"},
                          "p5": {"p_base_code": "p_place_none"}, "a6": {"reach_cm": 0}}}

    def cm(self, *, obj=None, to=None) -> dict:
        return {"hand": "RH", "frequency": 1, "narrative": "n",
                "object_vocab_id": str(obj.id) if obj else None, "to_vocab_id": str(to.id) if to else None,
                "cycle": {"seq": "CM", "rule_set_code": self.rs_code, "a0": {"reach_cm": 0}, "b1": {"b_code": "b_none"},
                          "g2": {"g_code": "g_grasp"}, "m3": {"m_components": []}, "x4": {"x_code": "x_none"},
                          "i5": {"i_code": "i_none"}, "a6": {"reach_cm": 0}}}


def _slots(row) -> dict:
    return {s["slot"]: (s["status"], s["reason"], (s["end"] or {}).get("source")) for s in row["slots"]}


async def _rows(client, ws_id) -> dict:
    r = await client.get(f"/api/v2/worksheets/{ws_id}/work-rows")
    assert r.status_code == 200, r.text
    return {i["id"]: [x["code"] for x in i["issues"]] for i in r.json()["items"]}


async def test_a_part_on_the_product_uses_the_fixture_zone(client, db_session):
    s = await Station().build(db_session)
    pick, place_on, cm_part, both = await _add(client, s.ws_id, [
        s.gm(obj=s.part, to=s.place),            # 去拿零件：自己的拿料區
        s.gm(obj=s.part2, to=s.part),            # 把背板裝到滑軌上：到哪裡用治具區
        s.cm(obj=s.part),                        # CM 的目標物在產品上：治具區
        s.gm(frm=s.part, obj=s.part2, to=s.part),  # 兩端都在產品上
    ])
    rows = {r["draft_id"]: r for r in (await _compute(client, s.ws_id)).json()["rows"]}
    a0 = next(x for x in rows[pick["id"]]["slots"] if x["slot"] == "a0")
    assert a0["end"]["zone_id"] == str(s.zones["PICK"]) and a0["end"]["source"] == "zone_center"
    a3 = next(x for x in rows[place_on["id"]]["slots"] if x["slot"] == "a3")
    assert a3["end"]["source"] == "fixture_for_part" and a3["end"]["zone_id"] == str(s.zones["FIX"])
    a0_cm = next(x for x in rows[cm_part["id"]]["slots"] if x["slot"] == "a0")
    assert a0_cm["end"]["source"] == "fixture_for_part"
    assert _slots(rows[both["id"]])["a3"][:2] == ("needs_ie", "same_fixture_endpoints"), "不算 0"
    # 零件只當到哪裡：不要求自己歸區（ADR-043 D1）
    from sqlalchemy import delete

    from ddm_v2.models.v2.zone import SkuObjectZone

    await db_session.execute(delete(SkuObjectZone).where(SkuObjectZone.vocab_item_id == s.part.id))
    await db_session.commit()
    issues = await _rows(client, s.ws_id)
    assert "object_not_zoned" not in issues[cm_part["id"]], "CM 的零件用治具區"
    assert "object_not_zoned" in issues[pick["id"]], "去拿滑軌（GM 目標物）要自己的拿料區"
    objs = {o["vocab_item_id"]: o for o in (await client.get(f"/api/v2/worksheets/{s.ws_id}/drafts/objects")).json()["objects"]}
    assert objs[str(s.part.id)]["needs_zone"] is True, "滑軌當過 GM 目標物：要自己的拿料區"
    assert objs[str(s.part2.id)]["needs_zone"] is True
    assert str(s.hand.id) not in objs


async def test_a_part_only_used_as_a_destination_needs_no_zone(client, db_session):
    s = await Station().build(db_session)
    from sqlalchemy import delete

    from ddm_v2.models.v2.zone import SkuObjectZone

    await db_session.execute(delete(SkuObjectZone).where(SkuObjectZone.vocab_item_id == s.part.id))
    await db_session.commit()
    (d,) = await _add(client, s.ws_id, [s.gm(obj=s.part2, to=s.part)])
    await _compute(client, s.ws_id)
    assert "object_not_zoned" not in (await _rows(client, s.ws_id))[d["id"]]
    objs = {o["vocab_item_id"]: o for o in (await client.get(f"/api/v2/worksheets/{s.ws_id}/drafts/objects")).json()["objects"]}
    assert objs[str(s.part.id)]["needs_zone"] is False and objs[str(s.part.id)]["roles"] == ["to"]


async def test_to_hand_and_missing_or_ambiguous_fixture_need_ie(client, db_session):
    s = await Station().build(db_session, fixtures=2)
    hand, amb = await _add(client, s.ws_id, [s.gm(obj=s.part, to=s.hand), s.gm(obj=s.part2, to=s.part)])
    rows = {r["draft_id"]: r for r in (await _compute(client, s.ws_id)).json()["rows"]}
    assert _slots(rows[hand["id"]])["a3"][:2] == ("needs_ie", "to_hand")
    assert _slots(rows[amb["id"]])["a3"][:2] == ("needs_ie", "fixture_ambiguous")
    objs = (await client.get(f"/api/v2/worksheets/{s.ws_id}/drafts/objects")).json()
    assert set(objs["fixture_zone_ids"]) == {str(s.zones["FIX"]), str(s.zones["FIX2"])}
    # 指定預設治具 → 用它；指定別的區域 → 422
    bad = await client.put(f"/api/v2/worksheets/{s.ws_id}/default-fixture", json={"zone_id": str(s.zones["PICK"])})
    assert bad.status_code == 422 and bad.json()["error"]["detail"]["code"] == "FIXTURE_ZONE_INVALID"
    assert (await client.put(f"/api/v2/worksheets/{s.ws_id}/default-fixture", json={"zone_id": str(s.zones["FIX2"])},
                             headers=await _viewer(client))).status_code == 403
    ok = await client.put(f"/api/v2/worksheets/{s.ws_id}/default-fixture", json={"zone_id": str(s.zones["FIX2"])})
    assert ok.status_code == 200 and ok.json()["default_fixture_zone_id"] == str(s.zones["FIX2"])
    rows = {r["draft_id"]: r for r in (await _compute(client, s.ws_id)).json()["rows"]}
    a3 = next(x for x in rows[amb["id"]]["slots"] if x["slot"] == "a3")
    assert a3["status"] == "suggested" and a3["end"]["zone_id"] == str(s.zones["FIX2"])
    # 換預設治具 → 草稿判計算過期
    await client.put(f"/api/v2/worksheets/{s.ws_id}/default-fixture", json={"zone_id": str(s.zones["FIX"])})
    assert "compute_stale" in (await _rows(client, s.ws_id))[amb["id"]]


async def test_zone_kind_rules_check_only_changed_items(client, db_session):
    s = await Station().build(db_session)
    url = f"/api/v2/worksheets/{s.ws_id}/object-zones"
    r = await client.put(url, json={"items": [{"vocab_item_id": str(s.part.id), "zone_id": str(s.zones["TOOL"])}]})
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "ZONE_KIND_MISMATCH"
    assert r.json()["error"]["detail"]["items"][0]["zone_type"] == "tool"
    r = await client.put(url, json={"items": [{"vocab_item_id": str(s.hand.id), "zone_id": str(s.zones["PICK"])}]})
    assert r.status_code == 422, "手不歸區"
    r = await client.put(url, json={"items": [{"vocab_item_id": str(s.place.id), "zone_id": str(s.zones["FIX"])}]})
    assert r.status_code == 200, "地點任何區都可以"
    # 搬移留下的不符歸區（零件在工具區）：同一請求裡沒動它就不擋
    from ddm_v2.models.v2.zone import SkuObjectZone

    oz = await db_session.get(SkuObjectZone, (s.layout_id, s.part2.id))
    oz.zone_id = s.zones["TOOL"]
    await db_session.commit()
    r = await client.put(url, json={"items": [{"vocab_item_id": str(s.part2.id), "zone_id": str(s.zones["TOOL"])},
                                              {"vocab_item_id": str(s.tool.id), "zone_id": str(s.zones["TOOL"])}]})
    assert r.status_code == 200, r.text
    (d,) = await _add(client, s.ws_id, [s.gm(obj=s.part2, to=s.place)])
    objs = {o["vocab_item_id"]: o for o in (await client.get(f"/api/v2/worksheets/{s.ws_id}/drafts/objects")).json()["objects"]}
    assert objs[str(s.part2.id)]["zone_ok"] is False and d, "需重新歸區"


async def test_changing_a_kind(client, db_session):
    s = await Station().build(db_session)
    url = f"/api/v2/vocab/{s.part.id}"
    # 正式詞彙：analyst 不行
    analyst = f"UT_OC_{uuid.uuid4().hex[:6]}"
    assert (await client.post("/api/v2/admin/users", json={"employee_no": analyst, "display_name": analyst,
                                                           "roles": ["analyst"]})).status_code == 200
    r = await client.patch(url, json={"kind": "tool"}, headers={"X-Username": analyst})
    assert r.status_code == 403
    # 有不符的歸區（拿料區）→ 409；確認後清掉
    r = await client.patch(url, json={"kind": "tool"})
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "VOCAB_KIND_ZONES_CONFLICT"
    assert r.json()["error"]["detail"]["count"] == 1
    r = await client.patch(url, json={"kind": "tool", "clear_conflicting_zones": True})
    assert r.status_code == 200 and r.json()["kind"] == "tool", r.text
    from ddm_v2.models.v2.zone import SkuObjectZone

    assert await db_session.get(SkuObjectZone, (s.layout_id, s.part.id)) is None
    # 零件 → 地點：拿料區對地點也合法，不清
    r = await client.patch(f"/api/v2/vocab/{s.part2.id}", json={"kind": "place"})
    assert r.status_code == 200 and r.json()["kind"] == "place"
    # 候選：analyst 可改
    cand = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": f"盒{uuid.uuid4().hex[:4]}",
                                                     "candidate_sku_id": str(s.sku_id)})).json()
    r = await client.patch(f"/api/v2/vocab/{cand['id']}", json={"kind": "place"}, headers={"X-Username": analyst})
    assert r.status_code == 200 and r.json()["kind"] == "place"


async def test_linking_matches_across_kinds_and_flags_a_mismatch(db_session):
    from test_vocab_candidates import _parsed, _seed_ws

    ws, _rs, _sku = await _seed_ws(db_session)
    rail = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=f"slide rail {uuid.uuid4().hex[:4]}")
    bin_ = WorkVocabItem(id=uuid.uuid4(), kind="place", name_zh=f"料盒{uuid.uuid4().hex[:4]}")
    db_session.add_all([rail, bin_])
    await db_session.commit()
    (d,) = await _parsed(db_session, ws.id, [{"action_id": "a1", "object_text": bin_.name_zh, "to_text": rail.name_zh}])
    assert d.content["to_vocab_id"] == str(rail.id), "到哪裡對到既有零件：同一個物件"
    assert d.content["object_vocab_id"] is None, "目標物不能是地點：不連"
    assert d.parse_snapshot["kind_mismatch"] == {"object": {"text": bin_.name_zh, "vocab_id": str(bin_.id),
                                                            "kind": "place"}}
    n = (await db_session.execute(
        select(WorkVocabItem).where(WorkVocabItem.name_zh == bin_.name_zh))).scalars().all()
    assert len(n) == 1, "不另建同名物件"
    # 「手」類詞寫在到哪裡 → 建成手
    (h,) = await _parsed(db_session, ws.id, [{"action_id": "a1", "object_text": "x", "to_text": "左手"}])
    hv = await db_session.get(WorkVocabItem, uuid.UUID(h.content["to_vocab_id"]))
    assert hv.kind == "hand"
