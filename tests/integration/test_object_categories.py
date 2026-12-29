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
                             headers=await _viewer(client))).status_code == 404  # Q2 改判：viewer 看不到別人的草稿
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


async def test_kind_change_to_and_from_hand_checks_the_draft_fields(client, db_session):
    """「手」是一般的類別選項（步驟 3、詞彙頁）：只有「到哪裡／從哪裡」格能放手；用在目標物格就不能改成手（409，列出格位）。"""
    s = await Station().build(db_session)
    async def mk(tag: str):
        return await client.post("/api/v2/vocab", json={"kind": "place", "name_zh": f"{tag}{uuid.uuid4().hex[:4]}",
                                                        "candidate_sku_id": str(s.sku_id)})

    as_to = (await mk("到")).json()
    as_obj = (await mk("物")).json()
    await _add(client, s.ws_id, [s.gm(obj=s.part, to=WorkVocabItem(id=uuid.UUID(as_to["id"])))])
    await _add(client, s.ws_id, [s.gm(obj=WorkVocabItem(id=uuid.UUID(as_obj["id"])), to=s.place)])
    r = await client.patch(f"/api/v2/vocab/{as_obj['id']}", json={"kind": "hand"})
    assert r.status_code == 409 and r.json()["error"]["detail"] == {
        "code": "VOCAB_KIND_FIELD_CONFLICT", "id": as_obj["id"], "fields": ["object_vocab_id"]}
    r = await client.patch(f"/api/v2/vocab/{as_to['id']}", json={"kind": "hand"})
    assert r.status_code == 200 and r.json()["kind"] == "hand", r.text
    r = await client.patch(f"/api/v2/vocab/{as_to['id']}", json={"kind": "place"})
    assert r.status_code == 200 and r.json()["kind"] == "place", "從手改出來也可以"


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


async def test_kind_change_keeps_frozen_exports_and_field_rules(client, db_session):
    """審查修正：已核准版本用到 → 不能改到或改離工具；草稿格放不下新類別 → 409；凍結版本釘住的設置版本歸區不清。"""
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow

    s = await Station().build(db_session)
    # 一份已核准的工時表（同 SKU、同設置版本）用到 part（目標物）
    pv2 = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v0", status="approved", created_by="IEC141289")
    ws2 = MostWorksheet(id=uuid.uuid4(), process_version_id=pv2.id, status="draft", revision_no=1,
                        layout_version_id=s.layout_id)
    db_session.add_all([pv2, ws2])
    await db_session.flush()
    db_session.add(WiRow(id=uuid.uuid4(), worksheet_id=ws2.id, seq_no=1, hand="RH", frequency=1,
                         object_vocab_id=s.part.id))
    await db_session.commit()
    # 草稿（這份）也用到它
    (d,) = await _add(client, s.ws_id, [s.gm(obj=s.part, to=s.place)])
    r = await client.patch(f"/api/v2/vocab/{s.part.id}", json={"kind": "tool"})
    assert r.status_code == 200, r.text
    new_id = uuid.UUID(r.json()["id"])
    assert new_id != s.part.id and r.json()["kind"] == "tool" and r.json()["name_zh"] == s.part.name_zh, \
        "已核准版本用到：另建新的工具物件（ADR-043，Howard 2026-12-21 選 B）"
    old = await db_session.get(WorkVocabItem, s.part.id)
    await db_session.refresh(old)
    assert (old.kind, old.deleted_at is not None, old.attributes["merged_into"]) == ("part", True, str(new_id)), \
        "舊的留給已凍結版本：類別不變"
    frozen = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws2.id))).scalars().one()
    assert frozen.object_vocab_id == s.part.id
    from ddm_v2.models.v2.wi_draft import WiDraftRow

    dr = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    await db_session.refresh(dr)
    assert dr.content["object_vocab_id"] == str(new_id), "草稿改指新的"
    from ddm_v2.models.v2.zone import SkuObjectZone

    assert await db_session.get(SkuObjectZone, (s.layout_id, new_id)) is None, "拿料區對工具不合法：不帶過去"
    # 現在可以歸到工具區
    rz = await client.put(f"/api/v2/worksheets/{s.ws_id}/object-zones",
                          json={"items": [{"vocab_item_id": str(new_id), "zone_id": str(s.zones["TOOL"])}]})
    assert rz.status_code == 200, rz.text
    objs = {o["vocab_item_id"]: o for o in
            (await client.get(f"/api/v2/worksheets/{s.ws_id}/drafts/objects")).json()["objects"]}
    assert objs[str(new_id)]["kind"] == "tool" and objs[str(new_id)]["zone_id"] == str(s.zones["TOOL"])
    # （ADR-044 起 LB 匯出不讀詞彙類別；已凍結版本仍指向類別不變的舊詞彙，上面已斷言）
    # 草稿裡當元件 → 改成地點不行（元件只能是零件）
    await _add(client, s.ws_id, [{**s.gm(obj=s.place, to=s.place), "component_vocab_id": str(s.part2.id)}])
    r = await client.patch(f"/api/v2/vocab/{s.part2.id}", json={"kind": "place"})
    assert r.status_code == 409 and r.json()["error"]["detail"] == {
        "code": "VOCAB_KIND_FIELD_CONFLICT", "id": str(s.part2.id), "fields": ["component_vocab_id"]}


async def test_merge_rules_and_saving_a_merged_id(client, db_session):
    """候選合併：工具只併工具；格位放不下目標類別 → 422。存檔帶被合併掉的 id → 改指保留者。"""
    s = await Station().build(db_session)
    c = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": f"件{uuid.uuid4().hex[:4]}",
                                                  "candidate_sku_id": str(s.sku_id)})).json()
    await _add(client, s.ws_id, [s.gm(obj=s.place, to=WorkVocabItem(id=uuid.UUID(c["id"])))])
    r = await client.post(f"/api/v2/vocab/{c['id']}/merge", json={"into_vocab_id": str(s.tool.id)})
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "VOCAB_MERGE_INVALID", "零件不併進工具"
    r = await client.post(f"/api/v2/vocab/{c['id']}/merge", json={"into_vocab_id": str(s.place.id)})
    assert r.status_code == 200, r.text  # 零件↔地點；到哪裡可放地點
    # 存檔時帶舊 id（畫面還沒更新）→ 改指
    from ddm_v2.services.v2 import vocab_candidate_service as cand

    assert await cand.merged_targets(db_session, {uuid.UUID(c["id"])}) == {uuid.UUID(c["id"]): s.place.id}


async def test_migration_merge_keeps_frozen_rows_and_moves_draft_refs(db_session):
    """v2_0063 的合併：草稿版本改指、凍結版本不動；工具不與零件或地點合併；外部碼不同不併；歸區移到保留者。"""
    import importlib.util
    import pathlib

    from sqlalchemy import text

    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
    from ddm_v2.models.v2.zone import SkuObjectZone

    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0063_vocab_object_categories.py"
    spec = importlib.util.spec_from_file_location("_v2_0063", p)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    s = await Station().build(db_session)
    name = f"rail{uuid.uuid4().hex[:6]}"
    keep = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=name)
    dup = WorkVocabItem(id=uuid.uuid4(), kind="place", name_zh=name.upper())
    tool = WorkVocabItem(id=uuid.uuid4(), kind="tool", name_zh=name)
    ext_a = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=f"x{name}", external_code=f"A-{name}")
    ext_b = WorkVocabItem(id=uuid.uuid4(), kind="place", name_zh=f"x{name}", external_code=f"B-{name}")
    db_session.add_all([keep, dup, tool, ext_a, ext_b])
    await db_session.flush()
    # 正式地點與候選零件同名：保留正式地點，但改成零件（零件放得進地點能放的每一格）
    plc = WorkVocabItem(id=uuid.uuid4(), kind="place", name_zh=f"box{name}")
    cprt = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=f"box{name}", status="candidate",
                         candidate_sku_id=s.sku_id, candidate_source="manual")
    db_session.add_all([plc, cprt])
    await db_session.flush()
    pv2 = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v0", status="approved", created_by="IEC141289")
    ws2 = MostWorksheet(id=uuid.uuid4(), process_version_id=pv2.id, status="draft", revision_no=1, content_hash="h")
    db_session.add_all([pv2, ws2])
    await db_session.flush()
    frozen = WiRow(id=uuid.uuid4(), worksheet_id=ws2.id, seq_no=1, hand="RH", frequency=1, to_vocab_id=dup.id)
    draft = WiRow(id=uuid.uuid4(), worksheet_id=s.ws_id, seq_no=1, hand="RH", frequency=1, to_vocab_id=dup.id)
    db_session.add_all([frozen, draft])
    assign(db_session, s.layout_id, dup.id, s.zones["FIX"])
    await db_session.commit()

    report = await db_session.run_sync(lambda sync: mig.merge_and_map(sync.connection()))
    await db_session.commit()
    for o in (keep, dup, tool, ext_a, ext_b, frozen, draft, plc, cprt):
        await db_session.refresh(o)
    assert (plc.deleted_at, plc.kind, cprt.attributes.get("merged_into")) == (None, "part", str(plc.id))
    assert any(line.startswith("保留者改零件") for line in report)
    assert dup.deleted_at is not None and dup.attributes["merged_into"] == str(keep.id)
    assert dup.kind == "place", "被併掉的保留自己的類別"
    assert keep.deleted_at is None
    assert tool.deleted_at is None, "工具不與零件、地點合併（LB 工具持有判定）"
    assert ext_a.deleted_at is None and ext_b.deleted_at is None, "外部碼不同：不併"
    assert frozen.to_vocab_id == dup.id, "已核准版本的列不改指"
    assert draft.to_vocab_id == keep.id, "草稿版本改指保留者"
    ch = (await db_session.execute(text("SELECT content_hash FROM most_worksheets WHERE id = :i"), {"i": ws2.id})).scalar()
    assert ch == "h", "已核准版本的雜湊不動"
    assert await db_session.get(SkuObjectZone, (s.layout_id, keep.id)) is not None, "歸區移到保留者"
    assert any(line.startswith("合併") and str(dup.id) in line for line in report)
    assert any(line.startswith("外部碼不同未併") for line in report)


async def test_kind_change_keeps_zones_in_layouts_pinned_by_frozen_worksheets(client, db_session):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.models.v2.zone import SkuObjectZone

    s = await Station().build(db_session)
    pv2 = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v0", status="approved", created_by="IEC141289")
    db_session.add(pv2)
    await db_session.flush()
    db_session.add(MostWorksheet(id=uuid.uuid4(), process_version_id=pv2.id, status="draft", revision_no=1,
                                 layout_version_id=s.layout_id))
    await db_session.commit()
    r = await client.patch(f"/api/v2/vocab/{s.part.id}", json={"kind": "tool"})
    assert r.status_code == 200, "不符的歸區都在凍結版本釘住的設置裡：不清、也不必問"
    assert await db_session.get(SkuObjectZone, (s.layout_id, s.part.id)) is not None


async def test_saving_a_merged_candidate_id_repoints_it(client, db_session):
    from test_vocab_candidates import _row, _save

    from ddm_v2.models.v2.worksheet import WiRow

    s = await Station().build(db_session)
    c = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": f"件{uuid.uuid4().hex[:4]}",
                                                  "candidate_sku_id": str(s.sku_id)})).json()
    assert (await client.post(f"/api/v2/vocab/{c['id']}/merge", json={"into_vocab_id": str(s.part.id)})).status_code == 200
    # 畫面還拿著候選的舊 id 存檔 → 改指正式詞彙
    r = await _save(client, s.ws_id, [_row(s.rs_code, object_vocab_id=c["id"])], 1)
    assert r.status_code == 200, r.text
    (row,) = (await db_session.execute(
        select(WiRow).where(WiRow.worksheet_id == s.ws_id))).scalars().all()
    assert row.object_vocab_id == s.part.id


async def test_carry_over_similar_hints_and_not_same(client, db_session):
    """ADR-043 D5：上一版用過的物件標沿用；新出現的附相似的上一版物件；按「不是」就不再提示；候選可合併到上一版的。"""
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow

    s = await Station().build(db_session)
    tag = uuid.uuid4().hex[:4]
    k2x = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=f"K2X{tag}")
    db_session.add(k2x)
    await db_session.flush()
    pv0 = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v0", status="approved", created_by="IEC141289")
    db_session.add(pv0)
    await db_session.flush()
    ws0 = MostWorksheet(id=uuid.uuid4(), process_version_id=pv0.id, status="draft", revision_no=1)
    db_session.add(ws0)
    await db_session.flush()
    db_session.add_all([WiRow(id=uuid.uuid4(), worksheet_id=ws0.id, seq_no=1, hand="RH", frequency=1, object_vocab_id=k2x.id),
                        WiRow(id=uuid.uuid4(), worksheet_id=ws0.id, seq_no=2, hand="RH", frequency=1,
                              object_vocab_id=s.part.id)])
    await db_session.commit()
    card = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": f"K2X{tag} card",
                                                     "candidate_sku_id": str(s.sku_id)})).json()
    hand_like = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": "M3",
                                                          "candidate_sku_id": str(s.sku_id)})).json()
    await _add(client, s.ws_id, [s.gm(obj=s.part, to=s.place),
                                 s.gm(obj=WorkVocabItem(id=uuid.UUID(card["id"])), to=s.place),
                                 s.gm(obj=WorkVocabItem(id=uuid.UUID(hand_like["id"])), to=s.place)])
    url = f"/api/v2/worksheets/{s.ws_id}/drafts/objects"
    objs = {o["vocab_item_id"]: o for o in (await client.get(url)).json()["objects"]}
    assert objs[str(s.part.id)]["carried"] is True and objs[card["id"]]["carried"] is False
    sim = objs[card["id"]]["similar"]
    assert [(x["vocab_item_id"], x["mergeable"]) for x in sim] == [(str(k2x.id), True)]
    assert objs[hand_like["id"]]["similar"] == []
    # 不是同一個 → 不再提示
    r = await client.post(f"{url}/not-same", json={"vocab_item_id": card["id"], "other_vocab_item_id": str(k2x.id)})
    assert r.status_code == 200, r.text
    objs = {o["vocab_item_id"]: o for o in (await client.get(url)).json()["objects"]}
    assert objs[card["id"]]["similar"] == []
    bad = await client.post(f"{url}/not-same", json={"vocab_item_id": card["id"], "other_vocab_item_id": card["id"]})
    assert bad.status_code == 422
    # 別 SKU 的候選不收
    from test_vocab_candidates import _seed_ws

    _w, _r, sku2 = await _seed_ws(db_session)
    other = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": f"別{tag}",
                                                      "candidate_sku_id": str(sku2.id)})).json()
    bad = await client.post(f"{url}/not-same", json={"vocab_item_id": card["id"], "other_vocab_item_id": other["id"]})
    assert bad.status_code == 422
    # 同 SKU 的草稿版本不算「上一版」（另存新檔、並行草稿）
    pvd = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v9", status="draft", created_by="IEC141289")
    db_session.add(pvd)
    await db_session.flush()
    wsd = MostWorksheet(id=uuid.uuid4(), process_version_id=pvd.id, status="draft", revision_no=1)
    db_session.add(wsd)
    await db_session.flush()
    db_session.add(WiRow(id=uuid.uuid4(), worksheet_id=wsd.id, seq_no=1, hand="RH", frequency=1,
                         object_vocab_id=uuid.UUID(card["id"])))
    await db_session.commit()
    objs = {o["vocab_item_id"]: o for o in (await client.get(url)).json()["objects"]}
    assert objs[card["id"]]["carried"] is False
    assert (await client.post(f"{url}/not-same", json={"vocab_item_id": card["id"], "other_vocab_item_id": str(k2x.id)},
                              headers=await _viewer(client))).status_code == 404  # Q2 改判：viewer 看不到別人的草稿


async def test_unreviewed_machine_english_does_not_identify(db_session):
    """ADR-043 D5：機器翻的英文名（還沒覆核）不能讓別的文字對到這個詞彙。"""
    from test_vocab_candidates import _seed_ws

    from ddm_v2.services.v2 import i18n_service
    from ddm_v2.services.v2 import vocab_candidate_service as cand

    ws, _rs, sku = await _seed_ws(db_session)
    tag = uuid.uuid4().hex[:6]
    v = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=f"滑軌{tag}", name_en=f"Slide rail {tag}")
    db_session.add(v)
    await db_session.flush()
    await i18n_service.upsert_review_state(db_session, entity_type="vocab_item", scope_key=str(v.id), field="name",
                                           source="machine", source_text=v.name_zh, translated_by="t",
                                           target_text=v.name_en, note=None)
    await db_session.commit()
    hit = await cand.resolve(db_session, sku_id=sku.id, kind="part", text=f"slide rail {tag}", source="ai")
    assert hit is not None and hit.id != v.id and hit.status == "candidate", "機器英文不算同一個"
    hit2 = await cand.resolve(db_session, sku_id=sku.id, kind="part", text=f"滑軌{tag}", source="ai")
    assert hit2.id == v.id


async def test_similar_to_a_tool_is_not_mergeable(client, db_session):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow

    s = await Station().build(db_session)
    tag = uuid.uuid4().hex[:4]
    drv = WorkVocabItem(id=uuid.uuid4(), kind="tool", name_zh=f"driver{tag}")
    db_session.add(drv)
    pv0 = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v0", status="approved", created_by="IEC141289")
    db_session.add(pv0)
    await db_session.flush()
    ws0 = MostWorksheet(id=uuid.uuid4(), process_version_id=pv0.id, status="draft", revision_no=1)
    db_session.add(ws0)
    await db_session.flush()
    db_session.add(WiRow(id=uuid.uuid4(), worksheet_id=ws0.id, seq_no=1, hand="RH", frequency=1, tool_vocab_id=drv.id))
    await db_session.commit()
    bit = (await client.post("/api/v2/vocab", json={"kind": "part", "name_zh": f"driver{tag} bit",
                                                    "candidate_sku_id": str(s.sku_id)})).json()
    await _add(client, s.ws_id, [s.gm(obj=WorkVocabItem(id=uuid.UUID(bit["id"])), to=s.place)])
    objs = {o["vocab_item_id"]: o for o in
            (await client.get(f"/api/v2/worksheets/{s.ws_id}/drafts/objects")).json()["objects"]}
    assert [(x["vocab_item_id"], x["mergeable"]) for x in objs[bit["id"]]["similar"]] == [(str(drv.id), False)], \
        "零件不併進工具：只提示、不給「是」"


async def test_same_chinese_name_candidate_is_shared_even_if_machine(db_session):
    """同 SKU、同中文名的候選一律共用（唯一索引），即使那個中文是未確認的機器譯名（ADR-043 D5 追記）。"""
    from test_vocab_candidates import _seed_ws

    from ddm_v2.services.v2 import vocab_candidate_service as cand

    _ws, _rs, sku = await _seed_ws(db_session)
    tag = uuid.uuid4().hex[:6]
    c = WorkVocabItem(id=uuid.uuid4(), kind="part", name_zh=f"螺絲{tag}", name_en=f"screw {tag}", status="candidate",
                      candidate_sku_id=sku.id, candidate_source="ai",
                      attributes={"name_zh_machine": {"by": "t", "from_en": f"screw {tag}"}, "name_origin_lang": "en"})
    db_session.add(c)
    await db_session.commit()
    hit = await cand.resolve(db_session, sku_id=sku.id, kind="part", text=f"螺絲{tag}", source="ai")
    assert hit.id == c.id



async def test_kind_split_repoints_every_draft_reference_and_back(client, db_session):
    """另建新物件：草稿工時表的列（content_hash 重算）、未寫入草稿的 parse_snapshot、外部碼、別 SKU 的草稿都跟著走；
    覆核清單只列現行那一筆；另存新檔改指保留者；工具 → 零件也一樣。"""
    from ddm_v2.models.v2.wi_draft import WiDraftRow
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow

    s = await Station().build(db_session)
    s.part.external_code = f"EXT-{uuid.uuid4().hex[:6]}"
    pv0 = ProcessVersion(id=uuid.uuid4(), sku_id=s.sku_id, version_no="v0", status="approved", created_by="IEC141289")
    db_session.add(pv0)
    await db_session.flush()
    ws0 = MostWorksheet(id=uuid.uuid4(), process_version_id=pv0.id, status="draft", revision_no=1)
    db_session.add(ws0)
    await db_session.flush()
    db_session.add(WiRow(id=uuid.uuid4(), worksheet_id=ws0.id, seq_no=1, hand="RH", frequency=1, object_vocab_id=s.part.id))
    draft_row = WiRow(id=uuid.uuid4(), worksheet_id=s.ws_id, seq_no=1, hand="RH", frequency=1, object_vocab_id=s.part.id)
    db_session.add(draft_row)
    await db_session.commit()
    s2 = await Station().build(db_session)  # 別的 SKU 的草稿也用同一個正式詞彙
    (d2,) = await _add(client, s2.ws_id, [s2.gm(obj=s.part, to=s2.place)])
    dr2 = await db_session.get(WiDraftRow, uuid.UUID(d2["id"]))
    dr2.parse_snapshot = {"complete": True, "objects": {"object_vocab_id": {"text": "x", "vocab_id": str(s.part.id)}}}
    await db_session.commit()

    r = await client.patch(f"/api/v2/vocab/{s.part.id}", json={"kind": "tool"})
    assert r.status_code == 200, r.text
    new_id = uuid.UUID(r.json()["id"])
    for o in (draft_row, dr2):
        await db_session.refresh(o)
    assert draft_row.object_vocab_id == new_id
    assert dr2.content["object_vocab_id"] == str(new_id)
    assert dr2.parse_snapshot["objects"]["object_vocab_id"]["vocab_id"] == str(new_id)
    new = await db_session.get(WorkVocabItem, new_id)
    old = await db_session.get(WorkVocabItem, s.part.id)
    await db_session.refresh(old)
    assert new.external_code and old.external_code is None and old.attributes["external_code_was"] == new.external_code
    names = [v["id"] for v in (await client.get("/api/v2/vocab", params={"q": s.part.name_zh})).json()]
    assert names == [str(new_id)], "主數據只看到現行那一筆"
    # 另存新檔（從已核准的 v0）：新草稿改指保留者
    r = await client.post(f"/api/v2/worksheets/{ws0.id}/clone")
    assert r.status_code in (200, 201), r.text
    cloned = uuid.UUID(r.json()["new_worksheet_id"])
    (crow,) = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == cloned))).scalars().all()
    assert crow.object_vocab_id == new_id
    # 反方向：工具 → 零件（已核准版本仍用舊的零件 id；新工具 id 沒有被凍結版本用到 → 直接改）
    r = await client.patch(f"/api/v2/vocab/{new_id}", json={"kind": "part"})
    assert r.status_code == 200 and r.json()["id"] == str(new_id) and r.json()["kind"] == "part"


async def test_human_values_on_uncomputable_slots_count_as_manual(client, db_session):
    """2026-12-21 驗收：算不出來的格位人自己填了 → 距離狀態「手動」，確認時不再擋；CM 按壓不需要 M 距離、A6 從目標物回來。"""
    from test_draft_distances import _as_parsed

    s = await Station().build(db_session)
    gm = s.gm(obj=s.part2, to=s.hand)  # 到手上：A3、A6 交 IE
    (d,) = await _add(client, s.ws_id, [gm])
    await _as_parsed(db_session, [d])
    rows = {r["draft_id"]: r for r in (await _compute(client, s.ws_id)).json()["rows"]}
    assert rows[d["id"]]["distance_status"] is None
    # 人填 A3、A6
    content = {**gm, "cycle": {**gm["cycle"], "a3": {"reach_cm": 10}, "a6": {"reach_cm": 10}}}
    assert (await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": content})).status_code == 200
    rows = {r["draft_id"]: r for r in (await _compute(client, s.ws_id)).json()["rows"]}
    assert rows[d["id"]]["distance_status"] == "manual"
    assert {x["slot"]: x["status"] for x in rows[d["id"]]["slots"]}["a3"] == "kept_manual"
    # CM：按壓零件、沒寫到哪裡
    cm = s.cm(obj=s.part2)
    cm["cycle"]["m3"] = {"m_components": [{"verb_code": "m_press", "distance_cm": 0}]}
    (c,) = await _add(client, s.ws_id, [cm])
    rows = {r["draft_id"]: r for r in (await _compute(client, s.ws_id)).json()["rows"]}
    st = {x["slot"]: x["status"] for x in rows[c["id"]]["slots"]}
    assert st == {"a0": "suggested", "m3": "not_needed", "a6": "suggested"}, st
    assert rows[c["id"]]["distance_status"] == "confirmed"
