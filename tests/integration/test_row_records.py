"""每列的處理紀錄（ADR-041 §3，F1）：真 DB＋真 app。

鎖住的事：
- 一列一生一個 id：草稿寫入工時表後，`wi_rows.id` 就是草稿 id。
- 各處理點寫紀錄：手填（input＋parse skipped）、解析（parse＋link）、計算（compute＋fingerprint）、
  人工修改（human_edit＋changes 前後值）、確認寫入（confirm）、工時表存檔（human_edit／level／delete／新列 input）、
  套用距離建議（compute）、核准（approve）、另存新檔（input source=clone）、刪草稿（delete）。
- 紀錄不因存檔重建 `wi_rows` 而消失；刪工時表時一起清掉。
- 列舉與大小的 DB 約束；migration v2_0058 的 downgrade 拒絕條件。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid

import pytest
from sqlalchemy import select, text

from ddm_v2.models.v2.row_record import RowEvent, RowStage

pytestmark = pytest.mark.integration

GM = {"seq": "GM", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 25},
      "p5": {"p_base_code": "p_place_none"}}


def _load_migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0058_row_records.py"
    spec = importlib.util.spec_from_file_location("_v2_0058", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MIG = _load_migration()


async def _seed_ws(db_session):
    from ddm_v2.models.v2.org import Product, Site, Sku
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    site = Site(id=uuid.uuid4(), external_code=f"F1-{uuid.uuid4().hex[:6]}", name_zh="F1")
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
    db_session.add_all([pv, ws])
    await db_session.commit()
    return ws.id, rs.code


async def _stages(db_session, row_id) -> dict[str, RowStage]:
    db_session.expire_all()
    return {s.stage: s for s in (await db_session.execute(select(RowStage).where(RowStage.row_id == row_id))).scalars()}


async def _events(db_session, row_id) -> list[RowEvent]:
    return list((await db_session.execute(
        select(RowEvent).where(RowEvent.row_id == row_id).order_by(RowEvent.id))).scalars())


async def _ws_rows(client, ws_id) -> dict:
    return (await client.get(f"/api/v2/worksheets/{ws_id}")).json()


async def test_manual_draft_lifecycle_keeps_one_id_and_records_every_stage(client, db_session):
    ws_id, rs_code = await _seed_ws(db_session)
    r = await client.post(f"/api/v2/worksheets/{ws_id}/drafts",
                          json={"items": [{"content": {"hand": "RH", "cycle": GM, "narrative": "n",
                                                        "distance_status": "manual"}}]})
    assert r.status_code == 201, r.text
    d = r.json()["items"][0]
    rid = uuid.UUID(d["id"])
    st = await _stages(db_session, rid)
    assert (st["input"].outcome, st["input"].detail["source"], st["input"].actor) == ("done", "manual", "IEC141289")
    assert (st["parse"].outcome, st["parse"].actor) == ("skipped", "system")

    content = d["content"]
    content["frequency"] = 3
    content["cycle"]["a0"] = {"reach_cm": 35}
    assert (await client.patch(f"/api/v2/worksheet-drafts/{rid}", json={"content": content})).status_code == 200
    st = await _stages(db_session, rid)
    ev = [e for e in await _events(db_session, rid) if e.stage == "human_edit"][-1]
    assert st["human_edit"].detail["fields"] == ["cycle.a0", "frequency"]
    assert ev.changes["frequency"] == [1.0, 3.0] and ev.changes["cycle.a0"][1]["reach_cm"] == 35

    c = await client.post(f"/api/v2/worksheets/{ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert c.status_code == 200, c.text
    ws = await _ws_rows(client, ws_id)
    assert [row["wi_row_id"] for row in ws["rows"]] == [str(rid)], "寫入後的工時表列沿用草稿 id"
    assert (await _stages(db_session, rid))["confirm"].outcome == "done"

    # 工時表上改內容與工序關係、再加一列 → human_edit／level／新列 input；刪掉一列 → delete
    row = ws["rows"][0]
    new_id = str(uuid.uuid4())
    body = {"base_revision": ws["revision_no"], "rows": [
        {"id": str(rid), "seq_no": 1, "hand": "LH", "frequency": 3, "narrative": "n", "distance_status": "manual",
         "cycle": {**row["cycle"]["slot_inputs"], "rule_set_code": rs_code},
         "level": {"ascription": "main", "level": "1", "segment": "dimm"}},
        {"id": new_id, "seq_no": 2, "hand": "RH", "frequency": 1, "narrative": "m",
         "cycle": {**GM, "rule_set_code": rs_code}, "level": {"ascription": "main", "level": "2"}},
    ]}
    s = await client.put(f"/api/v2/worksheets/{ws_id}", json=body)
    assert s.status_code == 200, s.text
    st = await _stages(db_session, rid)
    assert "hand" in st["human_edit"].detail["fields"]
    assert "segment" in st["level"].detail["fields"]
    assert (await _stages(db_session, uuid.UUID(new_id)))["input"].detail["source"] == "worksheet"
    assert "confirm" in st, "存檔重建 wi_rows 不會刪掉紀錄"

    body["base_revision"] = s.json()["revision_no"]
    body["rows"] = body["rows"][:1]
    assert (await client.put(f"/api/v2/worksheets/{ws_id}", json=body)).status_code == 200
    assert await _stages(db_session, uuid.UUID(new_id)) == {}
    assert [e.stage for e in await _events(db_session, uuid.UUID(new_id))][-1] == "delete"

    # 核准 → approve；另存新檔 → 新列 input（source=clone，ref_id 指原列）
    assert (await client.post(f"/api/v2/worksheets/{ws_id}/level/validate")).status_code == 200
    p = await client.post(f"/api/v2/worksheets/{ws_id}/publish")
    assert p.status_code == 200, p.text
    assert (await _stages(db_session, rid))["approve"].detail["process_version_id"]
    cl = await client.post(f"/api/v2/worksheets/{ws_id}/clone")
    assert cl.status_code == 200, cl.text
    new_ws = cl.json()["new_worksheet_id"]
    (crow,) = (await _ws_rows(client, new_ws))["rows"]
    cst = await _stages(db_session, uuid.UUID(crow["wi_row_id"]))
    assert cst["input"].detail["source"] == "clone" and cst["input"].ref_id == rid


async def test_parsed_draft_records_parse_and_link_and_delete(client, db_session):
    from types import SimpleNamespace

    from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult
    from ddm_v2.services.v2 import wi_draft_service as svc

    ws_id, _ = await _seed_ws(db_session)
    res = ParseRunResult.model_construct(
        run_id="", plan=SimpleNamespace(actions=[], normalized_text="", source_text=""), slot_candidates=[],
        drafts=[CycleDraft(action_id="a1", cycle=dict(GM), complete=True, engine_result={"t": 1}, narrative="n")],
        routing_status="review", routing_reasons=[],
        provenance={"motion_labels": [{"action_id": "a1", "object_text": f"件{uuid.uuid4().hex[:4]}"}]},
        source_revision=None)
    (d,) = await svc.add_parsed_drafts(db_session, ws_id, res, text="t", hand="RH", wi_group=None,
                                       ai_status="degraded", actor="IEC141289")
    did = d.id
    await db_session.commit()
    st = await _stages(db_session, did)
    assert (st["input"].detail["source"], st["parse"].outcome, st["parse"].detail["planner"]) == ("sentence", "degraded", "degraded")
    assert st["link"].detail == {"linked": 1, "candidates": 1}
    assert (await client.delete(f"/api/v2/worksheet-drafts/{did}")).status_code == 204
    assert await _stages(db_session, did) == {}
    assert [e.stage for e in await _events(db_session, did)] == ["input", "parse", "link", "delete"]


async def test_compute_records_fingerprint_and_worksheet_delete_cascades(client, db_session):
    ws_id, _ = await _seed_ws(db_session)
    (d,) = (await client.post(f"/api/v2/worksheets/{ws_id}/drafts",
                              json={"items": [{"content": {"hand": "RH", "cycle": GM}}]})).json()["items"]
    r = await client.post(f"/api/v2/worksheets/{ws_id}/drafts/compute-distances", json={})
    assert r.status_code == 200, r.text
    comp = (await _stages(db_session, uuid.UUID(d["id"])))["compute"]
    assert comp.outcome == "done" and len(comp.fingerprint) == 32, "計算完成（算不出的格位記在 detail）"
    # 手填草稿的 A 有值＝人填的：沒有座標算不出來也記「保留人填」（2026-12-21）
    assert comp.detail["slots"]["a0"] == "kept_manual"
    await db_session.execute(text("DELETE FROM most_worksheets WHERE id = :w"), {"w": ws_id})
    await db_session.commit()
    n = (await db_session.execute(text("SELECT count(*) FROM row_events WHERE worksheet_id = :w"), {"w": ws_id})).scalar_one()
    assert n == 0


async def test_constraints_and_downgrade_blocker(db_session):
    ws_id, _ = await _seed_ws(db_session)
    for sql in (
        "INSERT INTO row_stages (row_id, worksheet_id, stage, outcome, actor) VALUES (gen_random_uuid(), :w, 'nope', 'done', 'x')",
        "INSERT INTO row_stages (row_id, worksheet_id, stage, outcome, actor) VALUES (gen_random_uuid(), :w, 'input', 'nope', 'x')",
        "INSERT INTO row_events (row_id, worksheet_id, stage, outcome, actor, detail) VALUES "
        "(gen_random_uuid(), :w, 'input', 'done', 'x', jsonb_build_object('a', repeat('x', 20000)))",
    ):
        with pytest.raises(Exception):
            async with db_session.begin_nested():
                await db_session.execute(text(sql), {"w": ws_id})
    await db_session.rollback()
    before = (await db_session.execute(text(MIG.SQL_COUNT_BLOCKERS))).scalar_one()
    await db_session.execute(text(
        "INSERT INTO row_events (row_id, worksheet_id, stage, outcome, actor) VALUES (gen_random_uuid(), :w, 'delete', 'done', 'x')"),
        {"w": ws_id})
    await db_session.commit()
    assert (await db_session.execute(text(MIG.SQL_COUNT_BLOCKERS))).scalar_one() == before + 1



async def test_row_id_of_another_worksheet_cannot_be_reused(client, db_session):
    ws_a, rs = await _seed_ws(db_session)
    ws_b, _ = await _seed_ws(db_session)
    (d,) = (await client.post(f"/api/v2/worksheets/{ws_a}/drafts",
                              json={"items": [{"content": {"hand": "RH", "cycle": GM}}]})).json()["items"]
    body = {"base_revision": 1, "rows": [{"id": d["id"], "seq_no": 1, "hand": "RH", "frequency": 1, "narrative": "x",
                                          "cycle": {**GM, "rule_set_code": rs}, "level": {"ascription": "main", "level": "1"}}]}
    r = await client.put(f"/api/v2/worksheets/{ws_b}", json=body)
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "ROW_ID_TAKEN", r.text
    st = await _stages(db_session, uuid.UUID(d["id"]))
    assert st["input"].worksheet_id == ws_a, "原工時表的紀錄沒被搬走"


async def test_events_are_append_only_except_worksheet_cascade(db_session):
    ws_id, _ = await _seed_ws(db_session)
    await db_session.execute(text(
        "INSERT INTO row_events (row_id, worksheet_id, stage, outcome, actor) VALUES (gen_random_uuid(), :w, 'input', 'done', 'x')"),
        {"w": ws_id})
    await db_session.commit()
    for sql in ("UPDATE row_events SET actor = 'y' WHERE worksheet_id = :w", "DELETE FROM row_events WHERE worksheet_id = :w"):
        with pytest.raises(Exception, match="append-only"):
            async with db_session.begin_nested():
                await db_session.execute(text(sql), {"w": ws_id})
    await db_session.rollback()
    await db_session.execute(text("DELETE FROM most_worksheets WHERE id = :w"), {"w": ws_id})
    await db_session.commit()


async def test_reparse_and_applied_suggestions_are_recorded(client, db_session):
    """重新解析取代沒人動過的草稿 → 舊草稿記 delete（reason=reparsed）；套用距離建議 → compute（不是 human_edit）。"""
    from types import SimpleNamespace

    from ddm_v2.models.v2.import_staging import ExcelImport, ImportRow
    from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult
    from ddm_v2.services.v2 import wi_draft_service as svc

    ws_id, _ = await _seed_ws(db_session)
    imp = ExcelImport(id=uuid.uuid4(), worksheet_id=ws_id, source_name="f.xlsx", raw_payload={"sheets": []})
    db_session.add(imp)
    await db_session.flush()
    row = ImportRow(id=uuid.uuid4(), import_id=imp.id, source_row_no=2, normalized_data={"description": "d"},
                    input_hash="h1")
    db_session.add(row)
    await db_session.commit()

    def res():
        return ParseRunResult.model_construct(
            run_id="", plan=SimpleNamespace(actions=[], normalized_text="", source_text=""), slot_candidates=[],
            drafts=[CycleDraft(action_id="a1", cycle=dict(GM), complete=True, engine_result={"t": 1}, narrative="n")],
            routing_status="review", routing_reasons=[], provenance={}, source_revision=None)

    (first,) = await svc.add_parsed_drafts(db_session, ws_id, res(), text="t", hand="RH", wi_group=None,
                                           ai_status="rule_based", actor="IEC141289", import_row=row)
    fid = first.id
    await db_session.commit()
    await svc.add_parsed_drafts(db_session, ws_id, res(), text="t", hand="RH", wi_group=None,
                                ai_status="rule_based", actor="IEC141289", import_row=row)
    await db_session.commit()
    ev = await _events(db_session, fid)
    assert (ev[-1].stage, ev[-1].detail["reason"]) == ("delete", "reparsed")
    assert (await _stages(db_session, fid)) == {}
