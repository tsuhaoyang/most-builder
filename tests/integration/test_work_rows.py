"""步驟 4 統一列表與一次確認（ADR-041 §2.6、§3.4，F2）：真 DB＋真 app。

鎖住的事：
- GET work-rows：已寫入的工時表列在前（依 seq）、未寫入的草稿接在表尾；每列帶處理紀錄與檢查。
- 檢查：未歸區（擋）、距離缺（擋）、解析不完整（擋）、計算過期（自動）、AI 推定（提示）；「此動作無距離」不擋。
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
    ok, loose, empty = await _add(client, w.ws_id, [w.gm(frm=w.v_low, to=w.v_mid, obj=w.v_obj),
                                                     w.gm(frm=w.v_low, to=w.v_loose), w.gm()])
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
                           json={"content": {**w.gm(), "distance_status": "not_applicable"}})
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


async def test_parse_incomplete_blocks_and_ai_inferred_is_only_a_hint(client, db_session):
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
    assert _codes(by_id[b["id"]]) == ["ai_inferred"]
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
    assert (await client.get(f"/api/v2/worksheets/{w.ws_id}/work-rows", headers=viewer)).status_code == 403
    assert (await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm", json={"base_revision": 1},
                              headers=viewer)).status_code == 403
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
    (d,) = await _add(client, w.ws_id, [{**w.gm(), "distance_status": "not_applicable"}])
    row = await db_session.get(WiDraftRow, uuid.UUID(d["id"]))
    row.parse_snapshot = {"complete": True, "issues": ["ai_unknown_code"]}
    await db_session.commit()
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["ai_unknown_code"]
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "not_applicable", "narrative": "改過"}})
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
                           json={"content": {**w.gm(), "distance_status": "not_applicable"}})
    assert p.status_code == 200, p.text
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == ["ai_unknown_code"]
    r = await client.post(f"/api/v2/worksheets/{w.ws_id}/work-rows/confirm",
                          json={"base_revision": await _rev(client, w.ws_id)})
    assert r.status_code == 409 and r.json()["error"]["detail"]["rows"][0]["codes"] == ["ai_unknown_code"]
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "not_applicable", "wi_group": "核對過"}})
    assert p.status_code == 200, p.text
    assert _codes((await _rows(client, w.ws_id))["items"][0]) == []


# ═════════ 「已核對」：看過不認得的代碼、確認沒問題（不必改內容） ═════════

async def _unknown_code_draft(client, db_session, w, **extra):
    (d,) = await _add(client, w.ws_id, [{**w.gm(), "distance_status": "not_applicable"}])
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
                           json={"content": {**w.gm(), "distance_status": "not_applicable", "narrative": "先改內容"}})
    assert p.status_code == 200, p.text
    before = (await _rows(client, w.ws_id))["items"][0]["stages"]["human_edit"]
    assert (await client.post(_review_url(w, d["id"]))).json()["recorded"] is False, "改過內容就已算處理過，不再記"
    assert (await _rows(client, w.ws_id))["items"][0]["stages"]["human_edit"] == before


async def test_a_patch_after_the_review_keeps_the_review_and_the_row_confirmable(client, db_session):
    w = await World().build(db_session)
    d = await _unknown_code_draft(client, db_session, w)
    assert (await client.post(_review_url(w, d["id"]))).status_code == 200
    p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}",
                           json={"content": {**w.gm(), "distance_status": "not_applicable", "narrative": "核對後再改"}})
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
    (plain,) = await _add(client, w.ws_id, [{**w.gm(), "distance_status": "not_applicable"}])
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
    assert (await client.post(_review_url(w, d["id"]), headers=await _viewer(client))).status_code == 403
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
