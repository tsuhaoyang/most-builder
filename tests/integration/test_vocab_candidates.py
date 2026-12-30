"""候選物件（ADR-040 D2，V2）：真 DB＋真 app；外部 AI 用假的 port。

鎖住的事：
- 解析出的物件文字對到正式主數據（含同義詞、全形／大小寫）就用它；對不到 → 這個 SKU 的候選，同名共用一筆。
- AI 推定的 from／to 不採用、不建候選，只記在 `parse_snapshot.dropped_inferred`（ADR-043 D4）。
- `/vocab` 不帶 sku_id 看不到候選；帶了只看到該 SKU 的。從工時表新增物件（帶 candidate_sku_id）建成候選。
- 存檔：別的 SKU 的候選 → 422 VOCAB_CANDIDATE_OTHER_SKU；已合併的候選自動改指正式詞彙。
- 元件欄：存檔、讀回、另存新檔都帶著；敘述寫成「目標物的元件」。
- 合併：候選併入同類正式詞彙，列改指、候選名記成同義詞；不是候選或不同類 → 422 VOCAB_MERGE_INVALID；viewer 403。
- 核准：用到的候選升格成正式（保留來源、記升格人）；其間有同名正式詞彙 → 改指過去不升格。稽核記統計。
- migration v2_0057 的約束與 downgrade 拒絕條件。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from types import SimpleNamespace

import pytest
from _layout_builders import make_layout
from sqlalchemy import select, text

from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.worksheet import WiRow
from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult

pytestmark = pytest.mark.integration

GM_CYCLE = {"seq": "GM", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 25},
            "p5": {"p_base_code": "p_place_none"}}


def _load_migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0057_candidate_objects.py"
    spec = importlib.util.spec_from_file_location("_v2_0057", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MIG = _load_migration()


async def _seed_ws(db_session):
    """回傳 (ws, rs, sku) 的輕量快照（id／code），之後 expire_all 也不會觸發 lazy load。"""
    ws, rs, sku = await _seed_orm(db_session)
    return (SimpleNamespace(id=ws.id), SimpleNamespace(id=rs.id, code=rs.code), SimpleNamespace(id=sku.id))


async def _seed_orm(db_session):
    from ddm_v2.models.v2.org import Product, Site, Sku
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    site = Site(id=uuid.uuid4(), external_code=f"V2C-{uuid.uuid4().hex[:6]}", name_zh="V2C")
    db_session.add(site)
    await db_session.flush()
    product = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(product)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=product.id, sku_code=f"S-{uuid.uuid4().hex[:6]}", name_zh="S")
    db_session.add(sku)
    await db_session.flush()
    rs = await get_active_rule_set(db_session)
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status="draft", created_by="IEC141289")
    ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", default_rule_set_id=rs.id,
                       modeling_policy_version_id=MODELING_FACTORY_V1_ID, level_policy_version_id=LEVEL_FACTORY_V1_ID,
                       revision_no=1)
    db_session.add(pv)
    db_session.add(ws)
    await db_session.commit()
    return ws, rs, sku


def _uniq(base: str) -> str:
    return f"{base}{uuid.uuid4().hex[:5]}"


def _result(labels: list[dict]) -> ParseRunResult:
    drafts = [CycleDraft(action_id=lb["action_id"], cycle=dict(GM_CYCLE), complete=True,
                         engine_result={"total_tmu": 1}, narrative="n") for lb in labels]
    return ParseRunResult.model_construct(
        run_id="", plan=SimpleNamespace(actions=[], normalized_text="", source_text=""), slot_candidates=[], drafts=drafts,
        routing_status="review", routing_reasons=[], provenance={"motion_labels": labels}, source_revision=None,
    )


async def _parsed(db_session, ws_id, labels, *, ai_status="ai_service"):
    from ddm_v2.services.v2 import wi_draft_service as svc

    out = await svc.add_parsed_drafts(db_session, ws_id, _result(labels), text="t", hand="RH", wi_group=None,
                                      ai_status=ai_status, actor="IEC141289")
    await db_session.commit()
    return out


async def _active(db_session, kind, name, **attrs) -> WorkVocabItem:
    v = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=name, attributes=attrs or {})
    db_session.add(v)
    await db_session.commit()
    return SimpleNamespace(id=v.id, name_zh=name)


def _row(rs_code, *, seq=1, **vocab) -> dict:
    return {"id": str(uuid.uuid4()), "seq_no": seq, "hand": "RH", "frequency": 1, "narrative": "x",
            "cycle": {**GM_CYCLE, "rule_set_code": rs_code}, "level": {"ascription": "main", "level": str(seq)},
            **{k: str(v) for k, v in vocab.items()}}


async def _save(client, ws_id, rows, rev):
    return await client.put(f"/api/v2/worksheets/{ws_id}", json={"rows": rows, "base_revision": rev})


async def _viewer(client) -> dict:
    emp = f"UT_V2C_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users", json={"employee_no": emp, "display_name": emp, "roles": []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


# ═════════ 解析 → 詞彙 ═════════

async def test_parsed_text_uses_active_vocab_or_creates_one_candidate_per_name(db_session):
    ws, _rs, sku = await _seed_ws(db_session)
    known = _uniq("螺絲")
    act = await _active(db_session, "object", known, aliases=[f"{known}別名"])
    new = _uniq("假DIMM")
    out = await _parsed(db_session, ws.id, [
        {"action_id": "a1", "object_text": f"  {known}別名 "},           # 同義詞
        {"action_id": "a2", "object_text": new, "from_text": "料盒"},
        {"action_id": "a3", "object_text": new.upper()},                # 同名（英文不分大小寫）共用一筆
    ])
    assert out[0].content["object_vocab_id"] == str(act.id)
    c2, c3 = out[1].content["object_vocab_id"], out[2].content["object_vocab_id"]
    assert c2 and c2 == c3
    cand = await db_session.get(WorkVocabItem, uuid.UUID(c2))
    assert (cand.status, cand.candidate_sku_id, cand.candidate_source) == ("candidate", sku.id, "ai")
    assert out[1].content["from_vocab_id"]
    assert out[1].content["narrative"] is None, "連上詞彙後清掉解析時的佔位敘述"
    snap = out[1].parse_snapshot["objects"]["object_vocab_id"]
    assert snap == {"text": new, "vocab_id": c2, "candidate": True}


async def test_narrative_is_kept_when_nothing_is_linked(db_session):
    """沒有連到任何詞彙（沒有物件文字）→ 解析時的敘述保留。"""
    ws, _rs, _sku = await _seed_ws(db_session)
    out = await _parsed(db_session, ws.id, [{"action_id": "a1"}])
    assert out[0].content["narrative"] == "n"


async def test_inferred_locations_are_dropped_and_create_no_candidate(db_session):
    """ADR-043 D4：句子沒寫的位置留空、不建候選，只記在快照（稽核）；明寫的照常連詞彙。"""
    ws, _rs, sku = await _seed_ws(db_session)
    where, stated = _uniq("治具"), _uniq("料盒")
    out = await _parsed(db_session, ws.id, [{"action_id": "a1", "object_text": "x", "to_text": where,
                                             "to_inferred": True, "from_text": stated}])
    (d,) = out
    assert d.content["to_vocab_id"] is None
    assert d.content["from_vocab_id"], "明寫的位置照常連詞彙"
    assert d.parse_snapshot["dropped_inferred"] == {"to": where}
    assert "to_vocab_id" not in d.parse_snapshot["objects"]
    n = (await db_session.execute(select(WorkVocabItem).where(
        WorkVocabItem.candidate_sku_id == sku.id, WorkVocabItem.name_zh == where))).scalars().all()
    assert n == [], "推定的位置不建候選"


async def test_rule_based_parse_marks_rule_source(db_session):
    ws, _rs, _sku = await _seed_ws(db_session)
    out = await _parsed(db_session, ws.id, [{"action_id": "a1", "object_text": _uniq("板")}], ai_status="rule_based")
    v = await db_session.get(WorkVocabItem, uuid.UUID(out[0].content["object_vocab_id"]))
    assert v.candidate_source == "rule"


# ═════════ /vocab 可見範圍與新增 ═════════

async def test_vocab_list_hides_candidates_unless_sku_given(client, db_session):
    ws, _rs, sku = await _seed_ws(db_session)
    _ws2, _rs2, sku2 = await _seed_ws(db_session)
    name = _uniq("候選")
    r = await client.post("/api/v2/vocab", json={"kind": "object", "name_zh": name, "candidate_sku_id": str(sku.id)})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "candidate" and r.json()["candidate_source"] == "manual"
    again = await client.post("/api/v2/vocab", json={"kind": "object", "name_zh": f" {name} ",
                                                    "candidate_sku_id": str(sku.id)})
    assert again.json()["id"] == r.json()["id"], "同名候選共用"
    names = lambda resp: {v["name_zh"] for v in resp.json()}  # noqa: E731
    assert name not in names(await client.get("/api/v2/vocab", params={"q": name}))
    assert name in names(await client.get("/api/v2/vocab", params={"q": name, "sku_id": str(sku.id)}))
    assert name not in names(await client.get("/api/v2/vocab", params={"q": name, "sku_id": str(sku2.id)}))
    bad = await client.post("/api/v2/vocab", json={"kind": "gadget", "name_zh": "x", "candidate_sku_id": str(sku.id)})
    assert bad.status_code == 422
    # 舊類別名稱輸入仍收，回應給新類別（ADR-043 §5）
    assert r.json()["kind"] == "part"
    missing = await client.post("/api/v2/vocab", json={"kind": "object", "name_zh": "x",
                                                      "candidate_sku_id": str(uuid.uuid4())})
    assert missing.status_code == 404


# ═════════ 存檔：元件、別的 SKU、合併後舊 id ═════════

async def test_component_round_trips_and_shows_in_narrative(client, db_session):
    ws, rs, _sku = await _seed_ws(db_session)
    obj = await _active(db_session, "object", _uniq("主板"))
    comp = await _active(db_session, "component", _uniq("DIMM槽"))
    r = await _save(client, ws.id, [_row(rs.code, object_vocab_id=obj.id, component_vocab_id=comp.id)], 1)
    assert r.status_code == 200, r.text
    got = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()
    row = got["rows"][0]
    assert row["component_vocab_id"] == str(comp.id)
    assert f"{obj.name_zh}的{comp.name_zh}" in row["cycle"]["narrative"], row["cycle"]["narrative"]
    assert f"{comp.name_zh} of the {obj.name_zh}" in row["cycle"]["narrative_en"], row["cycle"]["narrative_en"]
    pub = await client.post(f"/api/v2/worksheets/{ws.id}/level/validate")
    assert pub.status_code == 200
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/publish")).status_code == 200
    clone = await client.post(f"/api/v2/worksheets/{ws.id}/clone")
    assert clone.status_code == 200, clone.text
    new_id = clone.json()["new_worksheet_id"]
    assert (await client.get(f"/api/v2/worksheets/{new_id}")).json()["rows"][0]["component_vocab_id"] == str(comp.id)


async def test_save_rejects_candidate_of_another_sku(client, db_session):
    ws, rs, _sku = await _seed_ws(db_session)
    _ws2, _rs2, sku2 = await _seed_ws(db_session)
    other = (await client.post("/api/v2/vocab", json={"kind": "object", "name_zh": _uniq("別人的"),
                                                      "candidate_sku_id": str(sku2.id)})).json()
    r = await _save(client, ws.id, [_row(rs.code, object_vocab_id=other["id"])], 1)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["detail"]["code"] == "VOCAB_CANDIDATE_OTHER_SKU"


async def test_merge_repoints_rows_records_alias_and_old_id_still_saves(client, db_session):
    ws, rs, sku = await _seed_ws(db_session)
    target = await _active(db_session, "object", _uniq("記憶體"))
    cname = _uniq("DIMM")
    cand = (await client.post("/api/v2/vocab", json={"kind": "object", "name_zh": cname,
                                                     "candidate_sku_id": str(sku.id)})).json()
    row = _row(rs.code, object_vocab_id=cand["id"])
    assert (await _save(client, ws.id, [row], 1)).status_code == 200
    listed = (await client.get(f"/api/v2/worksheets/{ws.id}/candidate-vocab")).json()
    assert [c["id"] for c in listed] == [cand["id"]] and listed[0]["row_count"] == 1

    assert (await client.post(f"/api/v2/vocab/{cand['id']}/merge", json={"into_vocab_id": str(target.id)},
                              headers=await _viewer(client))).status_code == 403
    hand = await _active(db_session, "hand", _uniq("左手"))  # 零件、地點、工具之間可併（ADR-043 D5）；手不行
    bad = await client.post(f"/api/v2/vocab/{cand['id']}/merge", json={"into_vocab_id": str(hand.id)})
    assert bad.status_code == 422 and bad.json()["error"]["detail"]["code"] == "VOCAB_MERGE_INVALID"
    ok = await client.post(f"/api/v2/vocab/{cand['id']}/merge", json={"into_vocab_id": str(target.id)})
    assert ok.status_code == 200 and ok.json()["id"] == str(target.id), ok.text

    db_session.expire_all()
    rows = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all()
    assert [r.object_vocab_id for r in rows] == [target.id]
    t = await db_session.get(WorkVocabItem, target.id)
    assert cname in t.attributes["aliases"]
    assert (await client.get(f"/api/v2/worksheets/{ws.id}/candidate-vocab")).json() == []
    # 畫面還拿著舊 id 存檔 → 改指正式詞彙
    r = await _save(client, ws.id, [row], 2)
    assert r.status_code == 200, r.text
    db_session.expire_all()
    rows = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all()
    assert [r.object_vocab_id for r in rows] == [target.id]
    # 之後同名文字直接對上正式詞彙（同義詞）
    out = await _parsed(db_session, ws.id, [{"action_id": "a1", "object_text": cname}])
    assert out[0].content["object_vocab_id"] == str(target.id)


# ═════════ 核准升格 ═════════

async def test_approve_promotes_candidates_or_merges_into_same_name(client, db_session):
    from ddm_v2.models.v2.audit import WorkflowAuditLog

    ws, rs, sku = await _seed_ws(db_session)
    a = (await client.post("/api/v2/vocab", json={"kind": "object", "name_zh": _uniq("新物件"),
                                                  "candidate_sku_id": str(sku.id)})).json()
    bname = _uniq("撞名")
    b = (await client.post("/api/v2/vocab", json={"kind": "to", "name_zh": bname,
                                                  "candidate_sku_id": str(sku.id)})).json()
    r = await _save(client, ws.id, [_row(rs.code, object_vocab_id=a["id"], to_vocab_id=b["id"])], 1)
    assert r.status_code == 200, r.text
    same = await _active(db_session, "to", bname)  # 其間有人建了同名正式詞彙
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/level/validate")).status_code == 200
    p = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert p.status_code == 200, p.text

    db_session.expire_all()
    va = await db_session.get(WorkVocabItem, uuid.UUID(a["id"]))
    assert (va.status, va.candidate_sku_id, va.candidate_source) == ("active", None, "manual")
    assert va.promoted_at is not None and va.promoted_by
    row = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalar_one()
    assert row.to_vocab_id == same.id
    vb = await db_session.get(WorkVocabItem, uuid.UUID(b["id"]))
    assert vb.deleted_at is not None
    log = (await db_session.execute(
        select(WorkflowAuditLog).where(WorkflowAuditLog.action == "approve")
        .order_by(WorkflowAuditLog.created_at.desc()).limit(1)
    )).scalar_one()
    assert log.payload == {"candidate_vocab": {"promoted": 1, "merged": 1}}
    names = {v["name_zh"] for v in (await client.get("/api/v2/vocab", params={"q": va.name_zh})).json()}
    assert va.name_zh in names, "升格後主數據頁看得到"


# ═════════ migration ═════════

async def test_constraints_and_downgrade_blockers(db_session):
    _ws, _rs, sku = await _seed_ws(db_session)
    with pytest.raises(Exception):
        async with db_session.begin_nested():
            await db_session.execute(text(
                "INSERT INTO work_vocab_items (id, kind, name_zh, status) VALUES (gen_random_uuid(), 'object', 'x', "
                "'candidate')"))
    with pytest.raises(Exception):
        async with db_session.begin_nested():
            await db_session.execute(text(
                "INSERT INTO work_vocab_items (id, kind, name_zh, status, candidate_sku_id, candidate_source) "
                "VALUES (gen_random_uuid(), 'object', 'x', 'candidate', :s, 'nope')"), {"s": sku.id})
    await db_session.rollback()
    before = (await db_session.execute(text(MIG.SQL_COUNT_BLOCKERS))).scalar_one()
    db_session.add(WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_uniq("c"), status="candidate",
                                 candidate_sku_id=sku.id, candidate_source="manual"))
    await db_session.commit()
    assert (await db_session.execute(text(MIG.SQL_COUNT_BLOCKERS))).scalar_one() == before + 1


# ═════════ 審查修正（2026-12-11）═════════

async def _zones(db_session, sku_id, *names, ws_id=None):
    """區域在 DSX 設置版本裡（ADR-041 §3.5 修訂）；測試直接寫一個含這些區域的版本。回傳區域 id（依 names 順序）。"""
    _v, zs = await make_layout(db_session, sku_id, [(n, "pick", (1.0 + i, 2.0, 3.0)) for i, n in enumerate(names)],
                              worksheet_id=ws_id)  # ADR-047：版本掛在並釘給這份工時表
    return [str(zs[n].id) for n in names]


async def _candidate(client, sku_id, name, kind="object"):
    r = await client.post("/api/v2/vocab", json={"kind": kind, "name_zh": name, "candidate_sku_id": str(sku_id)})
    assert r.status_code == 201, r.text
    return r.json()


async def test_merge_moves_object_zone_and_keeps_target_zone(client, db_session):
    ws, rs, sku = await _seed_ws(db_session)
    z1, z2 = await _zones(db_session, sku.id, _uniq("Z1"), _uniq("Z2"), ws_id=ws.id)
    t_free = await _active(db_session, "object", _uniq("無區"))
    t_zoned = await _active(db_session, "object", _uniq("有區"))
    a, b = await _candidate(client, sku.id, _uniq("A")), await _candidate(client, sku.id, _uniq("B"))
    put = await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": a["id"], "zone_id": z1}, {"vocab_item_id": b["id"], "zone_id": z1},
        {"vocab_item_id": str(t_zoned.id), "zone_id": z2}]})
    assert put.status_code == 200, put.text
    assert (await client.post(f"/api/v2/vocab/{a['id']}/merge", json={"into_vocab_id": str(t_free.id)})).status_code == 200
    assert (await client.post(f"/api/v2/vocab/{b['id']}/merge", json={"into_vocab_id": str(t_zoned.id)})).status_code == 200
    got = {i["vocab_item_id"]: i["zone_id"] for i in
           (await client.get(f"/api/v2/worksheets/{ws.id}/object-zones")).json()["items"]}
    assert got.get(str(t_free.id)) == z1, "候選的歸區轉給目標"
    assert got.get(str(t_zoned.id)) == z2, "目標已有歸區就保留目標的"
    assert a["id"] not in got and b["id"] not in got
    # 合併後區域可以刪（沒有孤兒歸區擋住）——z1 現在只剩 t_free
    _ = ws, rs


async def test_zone_rejects_candidate_of_other_sku(client, db_session):
    ws, _rs, sku = await _seed_ws(db_session)
    _ws2, _rs2, sku2 = await _seed_ws(db_session)
    (z,) = await _zones(db_session, sku.id, _uniq("Z"), ws_id=ws.id)
    other = await _candidate(client, sku2.id, _uniq("別人"))
    r = await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [{"vocab_item_id": other["id"], "zone_id": z}]})
    assert r.status_code == 404, r.text


async def test_merge_leaves_approved_versions_alone_and_is_audited(client, db_session):
    from ddm_v2.models.v2.audit import WorkflowAuditLog

    ws, rs, sku = await _seed_ws(db_session)
    target = await _active(db_session, "object", _uniq("正式"))
    c = await _candidate(client, sku.id, _uniq("候"))
    assert (await _save(client, ws.id, [_row(rs.code, object_vocab_id=c["id"])], 1)).status_code == 200
    # 把列硬塞進一份「已核准」的版本（正常流程不會發生：核准時會升格）
    from ddm_v2.models.v2.worksheet import ProcessVersion

    await db_session.execute(text("UPDATE process_versions SET status='approved' WHERE id = ("
                                  "SELECT process_version_id FROM most_worksheets WHERE id=:w)"), {"w": ws.id})
    await db_session.commit()
    r = await client.post(f"/api/v2/vocab/{c['id']}/merge", json={"into_vocab_id": str(target.id)})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    rows = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all()
    assert [r.object_vocab_id for r in rows] == [uuid.UUID(c["id"])], "已核准版本的列不動"
    log = (await db_session.execute(
        select(WorkflowAuditLog).where(WorkflowAuditLog.entity_id == uuid.UUID(c["id"]))
    )).scalar_one()
    assert (log.entity_type, log.action) == ("vocab_item", "merge")
    assert log.payload["into_vocab_id"] == str(target.id) and log.payload["rows"] == 0
    _ = ProcessVersion


async def test_candidate_list_needs_analyst_and_counts_drafts_separately(client, db_session):
    ws, _rs, _sku = await _seed_ws(db_session)
    out = await _parsed(db_session, ws.id, [{"action_id": "a1", "object_text": _uniq("只在草稿")}])
    cid = out[0].content["object_vocab_id"]
    assert (await client.get(f"/api/v2/worksheets/{ws.id}/candidate-vocab",
                             headers=await _viewer(client))).status_code == 404  # Q2 改判（2026-12-29）：viewer 看不到別人的草稿
    listed = (await client.get(f"/api/v2/worksheets/{ws.id}/candidate-vocab")).json()
    assert [(c["id"], c["row_count"], c["draft_row_count"]) for c in listed] == [(cid, 0, 1)]


async def test_candidate_rename_conflict_and_delete_in_use(client, db_session):
    ws, rs, sku = await _seed_ws(db_session)
    n1 = _uniq("甲")
    a, b = await _candidate(client, sku.id, n1), await _candidate(client, sku.id, _uniq("乙"))
    r = await client.patch(f"/api/v2/vocab/{b['id']}", json={"name_zh": f" {n1.upper()} "})
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "VOCAB_CANDIDATE_NAME_TAKEN", r.text
    assert (await _save(client, ws.id, [_row(rs.code, object_vocab_id=a["id"])], 1)).status_code == 200
    d = await client.delete(f"/api/v2/vocab/{a['id']}")
    assert d.status_code == 409 and d.json()["error"]["detail"]["code"] == "VOCAB_CANDIDATE_IN_USE", d.text
    assert (await client.delete(f"/api/v2/vocab/{b['id']}")).status_code == 204


async def test_english_narrative_when_names_missing(client, db_session):
    """候選沒有英文名時退回中文名；兩邊都有值才組 "X of the Y"。"""
    ws, rs, sku = await _seed_ws(db_session)
    obj = await _active(db_session, "object", _uniq("主板"))
    comp = await _candidate(client, sku.id, _uniq("槽"), kind="component")
    r = await _save(client, ws.id, [_row(rs.code, object_vocab_id=obj.id, component_vocab_id=comp["id"])], 1)
    assert r.status_code == 200, r.text
    en = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()["rows"][0]["cycle"]["narrative_en"]
    assert f"{comp['name_zh']} of the {obj.name_zh}" in en and " of the  " not in en


# ═════════ V6：poc006 的位置與元件經正式 AI 路徑進候選 ═════════

async def test_poc006_from_sentence_links_stated_locations_and_drops_inferred_ones(client, db_session, monkeypatch):
    """poc006 的自報旗標不讀（ADR-043 D4）：原句裡有的位置連詞彙，沒有的丟掉。"""
    import copy as _copy
    import os

    from ddm_v2.ai_integration import runtime as rt
    from ddm_v2.ai_integration.mapper import map_content
    from ddm_v2.ai_integration.ports import WiParseResult

    bundle = "most-wi-motion-parse-poc006"
    src, dst, comp = _uniq("料盒"), _uniq("主板"), _uniq("DIMM槽")
    motion = {
        "hand": "LH", "seq_kind": "GM", "sub_activity": "左手拿取假DIMM", "object": _uniq("假DIMM"),
        "from": src, "to": dst, "component": comp, "from_inferred": False, "to_inferred": False,
        "slots": {"s0_A": {"kind": "reach", "magnitude_cm": 35}, "s1_B": "b_stand", "s2_G": "g_pick_sel",
                  "s3": {"kind": "reach", "magnitude_cm": 2.5}, "s4": None,
                  "s5": {"base": "p_hold", "addon": ["a_align"]}, "s6_A": {"kind": "reach", "magnitude_cm": 2.5}},
    }

    class _Port:
        async def parse(self, requests, *, allow_lists, lane):
            (req,) = requests
            motions, issues = map_content({"motions": [_copy.deepcopy(motion)]}, allow_lists, source_text=req.wi_statement)
            return [WiParseResult(item_id=req.item_id, status="ok", motions=tuple(motions), issues=tuple(issues),
                                  provenance={"request_id": "req-6", "run_id": "run-6", "bundle_code": bundle,
                                              "model_served": "qwen2.5:7b", "prompt_version": "pv-6"})]

    for k in list(os.environ):
        if k.startswith("DDM_AI_SERVICE_"):
            monkeypatch.delenv(k, raising=False)
    rt.reset_for_tests(rt.AiRuntime(parser=_Port(), enabled=True, available=True, service_bundle_code=bundle))
    try:
        ws, _rs, _sku = await _seed_ws(db_session)
        r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence",
                              json={"text": f"從{src}拿起假DIMM放到{comp}", "hand": "LH"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["ai"]["status"] == "ai_service", body["ai"]
        (d,) = body["items"]
        c, objs = d["content"], d["parse_snapshot"]["objects"]
        assert {k: objs[k]["text"] for k in ("from_vocab_id", "component_vocab_id")} == \
            {"from_vocab_id": src, "component_vocab_id": comp}
        assert c["to_vocab_id"] is None and d["parse_snapshot"]["dropped_inferred"] == {"to": dst}, \
            "模型自報「明寫」也不信：原句沒有就丟"
        vf = await db_session.get(WorkVocabItem, uuid.UUID(c["from_vocab_id"]))
        vc = await db_session.get(WorkVocabItem, uuid.UUID(c["component_vocab_id"]))
        assert (vf.kind, vf.candidate_source) == ("place", "ai")
        assert (vc.kind, vc.candidate_source) == ("part", "ai")
    finally:
        rt.reset_for_tests()


async def test_merge_moves_the_candidates_assignment_in_every_layout_version(client, db_session):
    """歸區按設置版本記：SKU 有兩個版本時，候選在兩版裡的歸區都轉給目標（目標在該版已有歸區就保留目標的）。"""
    from ddm_v2.models.v2.zone import SkuObjectZone

    ws, _rs, sku = await _seed_ws(db_session)
    v1, zs1 = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1)), ("B", "pick", (2, 2, 2))])
    v2, zs2 = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1)), ("B", "pick", (2, 2, 2))])
    ids = {"v1": v1.id, "v2": v2.id, "a1": zs1["A"].id, "b1": zs1["B"].id, "a2": zs2["A"].id, "b2": zs2["B"].id}
    target = await _active(db_session, "object", _uniq("正式"))
    target_id = target.id
    cand = await _candidate(client, sku.id, _uniq("候"))
    cand_id = uuid.UUID(cand["id"])
    db_session.add_all([
        SkuObjectZone(layout_version_id=ids["v1"], vocab_item_id=cand_id, zone_id=ids["a1"], assigned_by="t"),
        SkuObjectZone(layout_version_id=ids["v2"], vocab_item_id=cand_id, zone_id=ids["a2"], assigned_by="t"),
        SkuObjectZone(layout_version_id=ids["v2"], vocab_item_id=target_id, zone_id=ids["b2"], assigned_by="t"),
    ])
    await db_session.commit()
    r = await client.post(f"/api/v2/vocab/{cand['id']}/merge", json={"into_vocab_id": str(target_id)})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    rows = (await db_session.execute(select(SkuObjectZone).where(
        SkuObjectZone.vocab_item_id.in_([cand_id, target_id])))).scalars().all()
    got = {(x.layout_version_id, x.vocab_item_id): x.zone_id for x in rows}
    assert got == {(ids["v1"], target_id): ids["a1"], (ids["v2"], target_id): ids["b2"]}, "v1 轉過去；v2 保留目標原本的"
    _ = ws
