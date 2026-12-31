"""步驟 4 統一列表與一次確認（ADR-041 §2.6、§3.4，F2）：真 DB＋真 app。

鎖住的事：
- GET work-rows：已寫入的工時表列在前（依 seq）、未寫入的草稿接在表尾；每列帶處理紀錄與檢查。
- 檢查：未歸區（擋）、距離缺（擋；GM 沒有「到哪裡」時指向到哪裡）、解析不完整（擋）、計算過期（自動）；「此動作無距離」不擋。
- POST work-rows/confirm：有擋下 → 409 ROWS_BLOCKED（列出列與代碼、整筆不做、revision 不變）；
  沒有 → 確認＋寫入一次做完（草稿 id 沿用為工時表列 id）；計算過期的先自動重算。
- 處理紀錄端點；viewer 403。
- 「已核對」：看過不認得的代碼、不必改內容就能放行（記一筆人工處理，冪等；只有帶這個提示的草稿可核對）。
"""
from __future__ import annotations

import uuid

import pytest
from _layout_builders import assign
from sqlalchemy import select
from test_draft_distances import World, _add, _as_parsed, _compute, _viewer

from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import WiRow

pytestmark = pytest.mark.integration


async def _rows(client, ws_id) -> dict:
    r = await client.get(f"/api/v2/worksheets/{ws_id}/work-rows")
    assert r.status_code == 200, r.text
    return r.json()


def _codes(item) -> list[str]:
    return [i["code"] for i in item["issues"]]


async def _rev(client, ws_id) -> int:
    return (await _rows(client, ws_id))["revision_no"]


async def test_list_shows_checks_and_confirm_is_blocked_until_fixed(client, db_session):
    w = await World().build(db_session)
    bare = w.gm()  # 沒有物件、A 也沒填（填了＝人填的距離，會記成手動）
    bare["cycle"] = {**bare["cycle"], "a0": {"reach_cm": 0}, "a3": {"reach_cm": 0}, "a6": {"reach_cm": 0}}
    ok, loose, empty = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj),
                                                     w.gm(frm=w.v_low, to=w.v_loose), bare])
    await _compute(client, w.ws_id)
    body = await _rows(client, w.ws_id)
    by_id = {i["id"]: i for i in body["items"]}
    assert _codes(by_id[ok["id"]]) == []
    assert _codes(by_id[loose["id"]]) == ["object_not_zoned"]
    assert by_id[loose["id"]]["issues"][0]["field"] == "to_vocab_id"
    assert _codes(by_id[empty["id"]]) == ["distance_missing"]
    assert by_id[ok["id"]]["stages"]["compute"]["outcome"] == "done"
    assert body["summary"]["unconfirmed"] == 3 and body["summary"]["blocked_rows"] == 2
    rev = body["revision_no"]

    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": rev})
    assert r.status_code == 409, r.text
    det = r.json()["error"]["detail"]
    assert det["code"] == "ROWS_BLOCKED" and det["blocked_count"] == 2
    assert {x["row_id"]: x["codes"] for x in det["rows"]} == {loose["id"]: ["object_not_zoned"],
                                                              empty["id"]: ["distance_missing"]}
    assert await _rev(client, w.ws_id) == rev  # 整筆不做

    # 處理：沒有物件的標「此動作無距離」、沒歸區的刪掉
    p = await client.patch(f"/api/v2/worksheet-drafts/{empty['id']}",
                           json={"content": {**w.gm(), "distance_status": "manual"}})
    assert p.status_code == 200, p.text
    assert (await client.delete(f"/api/v2/worksheet-drafts/{loose['id']}")).status_code == 204
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": rev})
    assert r.status_code == 200, r.text
    assert {d["id"] for d in r.json()["committed"]} == {ok["id"], empty["id"]}
    body = await _rows(client, w.ws_id)
    assert [(i["kind"], i["status"]) for i in body["items"]] == [("row", "written"), ("row", "written")]
    assert {i["id"] for i in body["items"]} == {ok["id"], empty["id"]}  # 一列一生一個 id
    assert body["items"][0]["total_tmu"] is not None
    assert body["items"][0]["stages"]["confirm"]["outcome"] == "done"


async def test_zoning_later_clears_the_block_and_stale_compute_is_redone_on_confirm(client, db_session):
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_loose)])
    await _compute(client, w.ws_id)
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["object_not_zoned"]
    # 在步驟 3 補歸區 → 不再擋，但計算過期（輸入指紋變了）
    assign(db_session, w.layout_id, w.v_loose.id, w.z_mid_id)
    await db_session.commit()
    item = (await _rows(client, w.ws_id))["items"][0]
    assert _codes(item) == ["compute_stale"] and item["issues"][0]["severity"] == "auto"
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": await _rev(client, w.ws_id)})
    assert r.status_code == 200, r.text  # 自動重算後距離狀態補上，不擋
    row = await db_session.get(WiRow, uuid.UUID(d["id"]))
    await db_session.refresh(row)
    assert row.distance_status in ("confirmed", "manual")  # 重算後補上（人填過的 99 保留＝手動）


async def test_parse_incomplete_blocks_and_old_inferred_marks_raise_nothing(client, db_session):
    w = await World().build(db_session)
    a, b = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid), w.gm(frm=w.v_low, to=w.v_mid)])
    await _as_parsed(db_session, [a, b])
    from ddm_v2.services.v2.wi_draft_service import cycle_hash

    ra = await db_session.get(WiDraftRow, uuid.UUID(a["id"]))
    ra.parse_snapshot = {**ra.parse_snapshot, "complete": False, "cycle_hash": cycle_hash(ra.content["cycle"])}
    rb = await db_session.get(WiDraftRow, uuid.UUID(b["id"]))
    rb.parse_snapshot = {**rb.parse_snapshot, "objects": {"from_vocab_id": {"vocab_id": str(w.v_low.id),
                                                                            "inferred": True}}}
    await db_session.commit()
    await _compute(client, w.ws_id)
    by_id = {i["id"]: i for i in (await _rows(client, w.ws_id))["items"]}
    assert "parse_incomplete" in _codes(by_id[a["id"]])
    assert _codes(by_id[b["id"]]) == [], "ai_inferred 已移除（ADR-043 D4）"
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": await _rev(client, w.ws_id)})
    assert r.status_code == 409 and [x["row_id"] for x in r.json()["error"]["detail"]["rows"]] == [a["id"]]


async def test_nothing_to_confirm_and_revision_conflict(client, db_session):
    w = await World().build(db_session)
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1})
    assert r.status_code == 422
    await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)])
    await _compute(client, w.ws_id)
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 99})
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "WORKSHEET_REVISION_CONFLICT", r.text
    still = (await db_session.execute(select(WiDraftRow.status).where(WiDraftRow.worksheet_id == w.ws_id))).scalars()
    assert set(still) == {"pending"}  # 整筆回滾，連確認也沒留下


async def test_events_and_rbac(client, db_session):
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)])
    await _compute(client, w.ws_id)
    ev = await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{d['id']}/events")
    assert ev.status_code == 200, ev.text
    assert {e["stage"] for e in ev.json()["items"]} >= {"input", "compute"}
    assert (await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{uuid.uuid4()}/events")).status_code == 404
    viewer = await _viewer(client)
    assert (await client.get(f"/api/v2/worksheets/{w.ws_id}/work-rows", headers=viewer)).status_code == 404  # Q2 改判：viewer 看不到別人的草稿
    assert (await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1},
                              headers=viewer)).status_code == 404
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/work-rows")).status_code == 404


async def test_never_computed_drafts_are_computed_on_confirm(client, db_session):
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)])
    item = (await _rows(client, w.ws_id))["items"][0]
    assert _codes(item) == ["compute_stale"] and item["issues"][0]["detail"] == {"reason": "never_computed"}
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": await _rev(client, w.ws_id)})
    assert r.status_code == 200, r.text
    row = await db_session.get(WiRow, uuid.UUID(d["id"]))
    await db_session.refresh(row)
    assert row.distance_status is not None


async def test_stale_draft_reason_is_listed_and_blocked_rows_only_count_drafts(client, db_session):
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm()])
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.stale_reason = "rule_set_changed"
    await db_session.commit()
    body = await _rows(client, w.ws_id)
    assert body["items"][0]["stale_reason"] == "rule_set_changed"
    assert body["summary"]["blocked_rows"] == 1 and body["summary"]["pending"] == 1


async def test_ai_unknown_code_blocks_until_edited(client, db_session):
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [{**w.gm(), "distance_status": "manual"}])
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.parse_snapshot = {"complete": True, "issues": ["ai_unknown_code"]}
    await db_session.commit()
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["ai_unknown_code"]
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "manual", "narrative": "改過"}})
    assert p.status_code == 200, p.text
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == []


async def test_frozen_version_is_reported_before_checks(client, db_session):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    w = await World().build(db_session)
    await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_loose)])
    ws = await db_session.get(MostWorksheet, w.ws_id)
    pv = await db_session.get(ProcessVersion, ws.process_version_id)
    pv.status = "approved"
    await db_session.commit()
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": int(ws.revision_no or 1)})
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "CONFLICT", r.text


async def test_marking_only_the_distance_does_not_count_as_handling_an_unknown_code(client, db_session):
    """只改距離狀態（例：批量標此動作無距離）不算「人處理過」：ai_unknown_code 仍擋。"""
    w = await World().build(db_session)
    (d,) = await _add(client, w.ws_id, [w.gm()])
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.parse_snapshot = {"complete": True, "issues": ["ai_unknown_code"]}
    await db_session.commit()
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "manual"}})
    assert p.status_code == 200, p.text
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["ai_unknown_code"]
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": await _rev(client, w.ws_id)})
    assert r.status_code == 409 and r.json()["error"]["detail"]["rows"][0]["codes"] == ["ai_unknown_code"]
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "manual", "wi_group": "核對過"}})
    assert p.status_code == 200, p.text
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == []


# ═════════ 「已核對」：看過不認得的代碼、確認沒問題（不必改內容） ═════════

async def _unknown_code_draft(client, db_session, w, **extra):
    (d,) = await _add(client, w.ws_id, [{**w.gm(), "distance_status": "manual"}])
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.parse_snapshot = {"complete": True, "issues": ["ai_unknown_code"], **extra}
    await db_session.commit()
    return d


def _review_url(w, row_id) -> str:
    return f"/api/v2/worksheets/{w.ws_id}/rows/{row_id}/review"


async def test_review_clears_the_unknown_code_block_without_editing_content(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["ai_unknown_code"]

    r = await client.post(_review_url(w, d["id"]))
    assert r.status_code == 200, r.text
    assert r.json() == {"row_id": d["id"], "recorded": True}
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == []
    # 內容與狀態沒動；處理紀錄多一筆「人工修改」，欄位名說明是核對
    (after,) = (await client.get(f"/api/v2/worksheets/{w.ws_id}/drafts")).json()["items"]
    assert after["status"] == "pending" and after["content"]["narrative"] == d["content"]["narrative"]
    events = (await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{d['id']}/events")).json()["items"]
    ev = next(e for e in events if e["stage"] == "human_edit")
    assert ev["actor"] == "IEC141289" and list(ev["changes"]) == ["reviewed_ai_unknown_code"]
    # 之後「確認全部」不再因這個提示擋下
    c = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": await _rev(client, w.ws_id)})
    assert c.status_code == 200, c.text


async def test_review_is_idempotent(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert (await client.post(_review_url(w, d["id"]))).json()["recorded"] is True
    again = await client.post(_review_url(w, d["id"]))
    assert again.status_code == 200 and again.json()["recorded"] is False
    events = (await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{d['id']}/events")).json()["items"]
    assert sum(1 for e in events if e["stage"] == "human_edit") == 1


async def test_review_only_adds_an_event_it_does_not_touch_the_row_stages_or_the_content(client, db_session):
    """核對不是改內容：不蓋掉上一次真正修改的人與時間、步驟列上不多一個「人工修改」點；但這一列算人動過（重新解析不整列取代）。"""
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert "human_edit" not in (await _rows(client, w.ws_id))["items"][0]["stages"]
    assert (await client.post(_review_url(w, d["id"]))).status_code == 200
    item = (await _rows(client, w.ws_id))["items"][0]
    assert "human_edit" not in item["stages"], "只追加事件，不寫現況"
    (after,) = (await client.get(f"/api/v2/worksheets/{w.ws_id}/drafts")).json()["items"]
    assert after["updated_by"] == "IEC141289" and after["content"] == d["content"]


async def test_review_keeps_the_stage_of_an_earlier_real_edit(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "manual", "narrative": "先改內容"}})
    assert p.status_code == 200, p.text
    before = (await _rows(client, w.ws_id))["items"][0]["stages"]["human_edit"]
    assert (await client.post(_review_url(w, d["id"]))).json()["recorded"] is False, "改過內容就已算處理過，不再記"
    assert (await _rows(client, w.ws_id))["items"][0]["stages"]["human_edit"] == before


async def test_a_patch_after_the_review_keeps_the_review_and_the_row_confirmable(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert (await client.post(_review_url(w, d["id"]))).status_code == 200
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "manual", "narrative": "核對後再改"}})
    assert p.status_code == 200, p.text
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == []
    c = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": await _rev(client, w.ws_id)})
    assert c.status_code == 200, c.text


async def test_review_works_on_a_draft_left_confirmed_by_the_old_flow(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.status, row.confirmed_by = "confirmed", "IEC141289"
    row.confirmed_at = row.created_at
    await db_session.commit()
    assert (await client.post(_review_url(w, d["id"]))).json()["recorded"] is True
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == []


async def test_review_is_refused_when_there_is_nothing_to_review(client, db_session):
    w = await World().build(db_session)
    (plain,) = await _add(client, w.ws_id, [{**w.gm(), "distance_status": "manual"}])
    r = await client.post(_review_url(w, plain["id"]))
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "CONFLICT", r.text
    assert r.json()["error"]["message"] == "這一列沒有需要核對的代碼", "訊息是給人看的，不是列 id"
    events = (await client.get(f"/api/v2/worksheets/{w.ws_id}/rows/{plain['id']}/events")).json()["items"]
    assert all(e["stage"] != "human_edit" for e in events)


async def test_review_only_clears_the_row_it_was_given(client, db_session):
    """一列的核對不影響另一列。"""
    w = await World().build(db_session)
    a = await _unknown_code_draft(client, db_session, w)
    b = await _unknown_code_draft(client, db_session, w)
    assert (await client.post(_review_url(w, a["id"]))).status_code == 200
    by_id = {i["id"]: i for i in (await _rows(client, w.ws_id))["items"]}
    assert _codes(by_id[a["id"]]) == [] and _codes(by_id[b["id"]]) == ["ai_unknown_code"]


async def test_review_rejects_unknown_rows_other_worksheets_and_viewers(client, db_session):
    w = await World().build(db_session)
    other = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert (await client.post(_review_url(w, uuid.uuid4()))).status_code == 404
    assert (await client.post(_review_url(other, d["id"]))).status_code == 404, "別張工時表的列不能核對"
    assert (await client.post(f"/api/v2/worksheets/{uuid.uuid4()}/rows/{d['id']}/review")).status_code == 404
    assert (await client.post(_review_url(w, d["id"]), headers=await _viewer(client))).status_code == 404  # Q2 改判
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["ai_unknown_code"], "被拒絕的核對不留紀錄"


async def test_review_rejects_written_rows(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert (await client.post(_review_url(w, d["id"]))).status_code == 200
    c = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": await _rev(client, w.ws_id)})
    assert c.status_code == 200, c.text
    r = await client.post(_review_url(w, d["id"]))
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "CONFLICT", r.text


async def test_review_is_refused_on_a_frozen_version(client, db_session):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    ws = await db_session.get(MostWorksheet, w.ws_id)
    pv = await db_session.get(ProcessVersion, ws.process_version_id)
    pv.status = "approved"
    await db_session.commit()
    assert (await client.post(_review_url(w, d["id"]))).status_code == 409


# ═════════ ADR-043 D4：一次性清理推定的位置（scripts/drop_inferred_locations.py）═════════

def _drop_script():
    import importlib.util
    import pathlib

    p = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "drop_inferred_locations.py"
    spec = importlib.util.spec_from_file_location("_drop_inferred_locations", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_cleanup_clears_inferred_locations_unless_a_person_changed_them(client, db_session):
    from ddm_v2.models.v2.row_record import RowEvent

    w = await World().build(db_session)
    a, b = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj), w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)])
    await _as_parsed(db_session, [a, b])
    for d in (a, b):
        row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
        row.parse_snapshot = {**row.parse_snapshot, "objects": {
            "from_vocab_id": {"text": "料盒", "vocab_id": str(w.v_low.id), "candidate": False},
            "to_vocab_id": {"text": "手", "vocab_id": str(w.v_mid.id), "candidate": False, "inferred": True}}}
    await db_session.commit()
    # b 的「到哪裡」人改過（換成別的再換回來也算）：保留
    for to in (w.v_loose, w.v_mid):
        p = await client.patch(f"/api/v2/worksheet-drafts/{b['id']}", json={"content": w.gm(frm=w.v_low, to=to, obj=w.v_obj)})
        assert p.status_code == 200, p.text

    mod = _drop_script()
    touched, _n, _confirmed = await mod.run(db_session)
    await db_session.commit()
    assert touched == {w.ws_id: [uuid.UUID(a["id"])]}, "只清 a；也只重算 a"

    ra = await db_session.get(WiDraftRow, uuid.UUID(a["id"]))
    rb = await db_session.get(WiDraftRow, uuid.UUID(b["id"]))
    await db_session.refresh(ra)
    await db_session.refresh(rb)
    assert ra.content["to_vocab_id"] is None and ra.content["from_vocab_id"] == str(w.v_low.id), "明寫的位置不動"
    assert ra.parse_snapshot["dropped_inferred"] == {"to": "手"}
    assert "to_vocab_id" not in ra.parse_snapshot["objects"]
    assert rb.content["to_vocab_id"] == str(w.v_mid.id), "人改過的格不清"
    ev = (await db_session.execute(select(RowEvent).where(RowEvent.row_id == ra.id, RowEvent.stage == "link"))).scalars().all()
    assert [(e.actor, e.detail.get("reason")) for e in ev] == [("system", "adr043_drop_inferred")]
    # 重算後 a 的 A3／A6 算不出來 → 待補：到哪裡
    item = next(i for i in (await _rows(client, w.ws_id))["items"] if i["id"] == a["id"])
    assert [(i["code"], i["field"]) for i in item["issues"]] == [("distance_missing", "to_vocab_id")]
    # 冪等：再跑一次什麼都不改
    assert await mod._clean_drafts(db_session) == {}


async def test_cleanup_also_drops_locations_the_current_rule_finds_inferred(client, db_session):
    """舊快照沒標推定、但拿原句以現行規則判斷是推定（例：模型編的「到手」）→ 也清；原句有寫的保留。"""
    from datetime import datetime, timezone

    from ddm_v2.models.v2.ai_ops import AiDeploymentBundle, AiParseRun
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    w = await World().build(db_session)
    (a,) = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj)])
    await _as_parsed(db_session, [a])
    rs = await get_active_rule_set(db_session)
    tag = uuid.uuid4().hex[:8]
    bundle = AiDeploymentBundle(id=uuid.uuid4(), code=f"D4-{tag}", kind="rule_based", status="draft",
                                created_by="t", created_at=datetime.now(timezone.utc))
    db_session.add(bundle)
    await db_session.flush()
    run = AiParseRun(id=uuid.uuid4(), source_kind="interactive", raw_text="右手從料盒拿取螺絲",
                     normalized_text="右手從料盒拿取螺絲", input_hash=f"d4-{tag}", context_hash=f"ctx-{tag}",
                     rule_set_id=rs.id, bundle_id=bundle.id, plan={"actions": []}, slot_candidates=[], drafts=[],
                     routing_status="review", routing_reasons=[], created_by="t", created_at=datetime.now(timezone.utc))
    db_session.add(run)
    await db_session.flush()
    row = await db_session.get(WiDraftRow, uuid.UUID(a["id"]))
    row.ai_parse_run_id = run.id
    row.parse_snapshot = {**row.parse_snapshot, "objects": {
        "from_vocab_id": {"text": "料盒", "vocab_id": str(w.v_low.id), "candidate": False},
        "to_vocab_id": {"text": "手", "vocab_id": str(w.v_mid.id), "candidate": False}}}
    await db_session.commit()
    touched = await _drop_script()._clean_drafts(db_session)
    await db_session.commit()
    await db_session.refresh(row)
    assert touched == {w.ws_id: [row.id]}
    assert row.content["to_vocab_id"] is None and row.parse_snapshot["dropped_inferred"] == {"to": "手"}
    assert row.content["from_vocab_id"] == str(w.v_low.id), "原句有寫「料盒」：保留"


async def test_cleanup_soft_deletes_only_unreferenced_inferred_candidates_and_dry_run_rolls_back(client, db_session):
    from ddm_v2.models.v2.vocab import WorkVocabItem

    w = await World().build(db_session)

    def cand(name):
        return WorkVocabItem(id=uuid.uuid4(), kind="to", name_zh=f"{name}{uuid.uuid4().hex[:6]}", status="candidate",
                             candidate_sku_id=w.sku_id, candidate_source="ai_inferred")

    orphan, in_draft, zoned = cand("孤兒"), cand("草稿用"), cand("有歸區")
    db_session.add_all([orphan, in_draft, zoned])
    await db_session.flush()
    assign(db_session, w.layout_id, zoned.id, w.z_mid_id)
    await db_session.commit()
    await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=in_draft, obj=w.v_obj)])

    mod = _drop_script()
    # dry-run：照做後回滾，什麼都不留
    await mod.main(apply=False)
    for v in (orphan, in_draft, zoned):
        await db_session.refresh(v)
        assert v.deleted_at is None
    _touched, n, _c = await mod.run(db_session)
    await db_session.commit()
    for v in (orphan, in_draft, zoned):
        await db_session.refresh(v)
    assert orphan.deleted_at is not None and not orphan.is_active
    assert in_draft.deleted_at is None, "仍被草稿引用：保留"
    assert zoned.deleted_at is None, "有歸區：保留（歸區是使用者資料）"
    assert n >= 1


async def test_a_human_value_on_an_uncomputable_slot_lets_the_row_be_confirmed(client, db_session):
    """2026-12-21 驗收：算不出來的格位（例：沒寫到哪裡）人自己填了 A3、A6 → 距離狀態手動，確認不再被距離缺擋下。"""
    w = await World().build(db_session)
    c = w.gm(frm=w.v_low, obj=w.v_obj)  # 沒有到哪裡
    (d,) = await _add(client, w.ws_id, [c])
    await _as_parsed(db_session, [d])
    content = {**c, "cycle": {**c["cycle"], "a3": {"reach_cm": 10}, "a6": {"reach_cm": 10}}}
    assert (await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": content})).status_code == 200
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": await _rev(client, w.ws_id)})
    assert r.status_code == 200, r.text
    row = await db_session.get(WiRow, uuid.UUID(d["id"]))
    await db_session.refresh(row)
    assert row.distance_status == "manual"


async def test_summary_review_rows_counts_ai_hint_drafts_without_block(client, db_session):
    """ADR-041 追記 2026-12-30：review_rows＝只有 AI 審核提示（不擋）的草稿數；有 block 的歸 blocked_rows、不重複算。"""
    w = await World().build(db_session)
    bare = w.gm()
    bare["cycle"] = {**bare["cycle"], "a0": {"reach_cm": 0}, "a3": {"reach_cm": 0}, "a6": {"reach_cm": 0}}
    plain, hint_only, hint_and_block = await _add(client, w.ws_id, [
        {**w.gm(), "distance_status": "manual"}, {**w.gm(), "distance_status": "manual"}, bare])
    for d, issues in ((hint_only, ["ai_possible_duplicate"]), (hint_and_block, ["ai_semantic_mismatch:m_teartape"])):
        row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
        row.parse_snapshot = {"complete": True, "issues": issues}
    await db_session.commit()
    body = await _rows(client, w.ws_id)
    by_id = {i["id"]: i for i in body["items"]}
    assert "ai_possible_duplicate" in _codes(by_id[hint_only["id"]])
    assert "distance_missing" in _codes(by_id[hint_and_block["id"]]) and "ai_semantic_mismatch" in _codes(by_id[hint_and_block["id"]])
    assert _codes(by_id[plain["id"]]) == []
    # blocked_rows 定義不變（只數有擋下問題的）；review_rows 只數沒有擋下問題、卻有提示的
    assert body["summary"]["blocked_rows"] == 1 and body["summary"]["review_rows"] == 1
    # 提示不擋確認：只剩 hint_only＋plain 時確認成功
    assert (await client.delete(f"/api/v2/worksheet-drafts/{hint_and_block['id']}")).status_code == 204
    body = await _rows(client, w.ws_id)
    assert body["summary"]["blocked_rows"] == 0 and body["summary"]["review_rows"] == 1
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": body["revision_no"]})
    assert r.status_code == 200, r.text
    assert (await _rows(client, w.ws_id))["summary"]["review_rows"] == 0  # 草稿已寫入，不再計
