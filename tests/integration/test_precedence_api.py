"""ADR-046：明確前置圖 API（GET／PUT／layout）、整份存檔不丟線、另存新檔、LB 匯出（explicit 模式）。

用 demo 工時表 clone 出隔離的草稿（同 test_export.py）；DB 未種 demo 時 skip。
"""
from __future__ import annotations

import uuid

import pytest
from _precedence_builders import OBJ, _edge, _four_level_rows, _get, _gm, _new_ws, _put, _put_body

pytestmark = pytest.mark.integration


# ── GET ──

async def test_get_level_mode_returns_derived_edges_groups_atomics(client):
    rows = _four_level_rows()
    ws = await _new_ws(client, rows)
    g = await _get(client, ws)
    ids = [r["id"] for r in rows]
    assert g["mode"] == "level" and g["derive_issue"] is None and g["layout"] is None
    assert {(e["wi_row_id"], e["pred_wi_row_id"]) for e in g["edges"]} == {
        (ids[1], ids[0]), (ids[2], ids[1]), (ids[3], ids[2])}
    assert g["groups"] == [{"key": "cub5", "members": [ids[1], ids[2]]}]
    assert g["atomics"] == [{"key": "wcub3", "group": "cub5", "members": [ids[2]], "mixed_groups": False}]


async def test_get_level_mode_with_bad_level_reports_issue_and_no_edges(client):
    ws = await _new_ws(client, [_gm(1, {"ascription": "main", "level": "1/3"}), _gm(2)])
    g = await _get(client, ws)
    assert g["mode"] == "level" and g["edges"] == [] and g["derive_issue"] == "E_LEVEL_DISCRETE_UNSUPPORTED"


async def test_get_404_and_viewer_cannot_read_others_draft(client):
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/precedence")).status_code == 404
    ws = await _new_ws(client, [_gm(1)])
    r = await client.get(f"/api/v2/worksheets/{ws}/precedence", headers={"X-Username": "viewer_user"})
    assert r.status_code == 404  # Q2 改判（2026-12-29）：viewer 看不到別人的草稿


# ── PUT ──

async def test_put_converts_to_explicit_bumps_revision_and_clears_level(client, db_session):
    from sqlalchemy import text as sql

    rows = _four_level_rows()
    ws = await _new_ws(client, rows)
    ids = [r["id"] for r in rows]
    before = (await client.get(f"/api/v2/worksheets/{ws}")).json()
    g = await _get(client, ws)
    body = _put_body(g, edges=[_edge(ids[3], ids[0]), _edge(ids[3], ids[1])])  # 多分支：4 等 1、2；3 沒有線
    r = await _put(client, ws, body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mode"] == "explicit" and out["revision_no"] == before["revision_no"] + 1
    assert {(e["wi_row_id"], e["pred_wi_row_id"]) for e in out["edges"]} == {(ids[3], ids[0]), (ids[3], ids[1])}
    assert out["groups"] == g["groups"] and out["atomics"] == g["atomics"]
    after = (await client.get(f"/api/v2/worksheets/{ws}")).json()
    assert after["precedence_mode"] == "explicit" and after["content_hash"] != before["content_hash"]
    for row in after["rows"]:
        lv = row["level"]
        assert (lv["level"], lv["ascription"], lv["parent_countersignature"], lv["order"]) == (None,) * 4
    cs = {row["wi_row_id"]: row["level"]["countersignature"] for row in after["rows"]}
    assert cs[ids[1]] == cs[ids[2]] == "cub5" and cs[ids[0]] is None
    # 稽核與處理紀錄
    n = (await db_session.execute(sql(
        "select count(*) from workflow_audit_log where action='precedence_replace' and entity_id="
        "(select process_version_id from most_worksheets where id=:w)"), {"w": ws})).scalar_one()
    assert n == 1
    n = (await db_session.execute(sql(
        "select count(*) from row_events where worksheet_id=:w and stage='level' and detail->>'via'='precedence'"),
        {"w": ws})).scalar_one()
    assert n >= 1


async def test_put_does_not_touch_other_level_attributes(client, db_session):
    from sqlalchemy import text as sql

    rows = [_gm(1, {"ascription": "main", "level": "1", "offline": True, "station_pin": 2, "machine_unattended": True}), _gm(2)]
    ws = await _new_ws(client, rows)
    r = await _put(client, ws, _put_body(await _get(client, ws)))
    assert r.status_code == 200, r.text
    row = (await db_session.execute(sql(
        "select offline, station_pin, machine_unattended from level_entries where wi_row_id=:r"), {"r": rows[0]["id"]})).one()
    assert tuple(row) == (True, 2, True)


async def test_put_cycle_422_with_row_ids(client):
    rows = [_gm(1), _gm(2), _gm(3)]
    ws = await _new_ws(client, rows)
    ids = [r["id"] for r in rows]
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g, edges=[_edge(ids[1], ids[0]), _edge(ids[2], ids[1]), _edge(ids[0], ids[2])]))
    assert r.status_code == 422
    d = r.json()["error"]["detail"]
    assert d["code"] == "PRECEDENCE_CYCLE" and set(d["wi_row_ids"]) == set(ids)
    assert (await _get(client, ws))["revision_no"] == g["revision_no"]  # 沒寫入


async def test_put_atomic_cross_group_422(client):
    rows = [_gm(1), _gm(2)]
    ws = await _new_ws(client, rows)
    ids = [r["id"] for r in rows]
    g = await _get(client, ws)
    body = _put_body(g, groups=[{"key": "cub1", "members": [ids[0]]}, {"key": "cub2", "members": [ids[1]]}],
                     atomics=[{"key": "wcub1", "group": "cub1", "members": ids}])
    r = await _put(client, ws, body)
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "ATOMIC_CROSS_GROUP"


async def test_put_unknown_row_422(client):
    ws = await _new_ws(client, [_gm(1)])
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g, edges=[_edge(str(uuid.uuid4()), str(uuid.uuid4()))]))
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_ROW_UNKNOWN"


async def test_put_row_from_another_worksheet_is_unknown(client):
    rows_a, rows_b = [_gm(1), _gm(2)], [_gm(1), _gm(2)]
    ws_a = await _new_ws(client, rows_a)
    await _new_ws(client, rows_b)
    r = await _put(client, ws_a, _put_body(await _get(client, ws_a), edges=[_edge(rows_a[0]["id"], rows_b[0]["id"])]))
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_ROW_UNKNOWN"


async def test_put_row_in_two_groups_and_bad_key_422(client):
    rows = [_gm(1)]
    ws = await _new_ws(client, rows)
    g = await _get(client, ws)
    rid = rows[0]["id"]
    r = await _put(client, ws, _put_body(g, groups=[{"key": "cub1", "members": [rid]}, {"key": "cub2", "members": [rid]}]))
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_GROUP_INVALID"
    r = await _put(client, ws, _put_body(g, groups=[{"key": "cub9000", "members": [rid]}]))
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_GROUP_INVALID"


async def test_put_stale_revision_409(client):
    ws = await _new_ws(client, [_gm(1)])
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g, expected_revision_no=g["revision_no"] + 5))
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "WORKSHEET_REVISION_CONFLICT"


async def test_put_requires_analyst_and_existing_worksheet(client):
    ws = await _new_ws(client, [_gm(1)])
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g), headers={"X-Username": "viewer_user"})
    assert r.status_code == 404  # Q2 改判：守門先於角色門檻
    r = await client.put(f"/api/v2/worksheets/{uuid.uuid4()}/precedence", json=_put_body(g))
    assert r.status_code == 404


async def test_frozen_version_cannot_change_edges_or_layout(client):
    ws = await _new_ws(client, [_gm(1), _gm(2)])
    g = await _get(client, ws)
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    pub = await client.post(f"/api/v2/worksheets/{ws}/publish")
    assert pub.status_code == 200, pub.text
    r = await _put(client, ws, _put_body(g))
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "CONFLICT"
    r = await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": {"cards": {}}})
    assert r.status_code == 409
    assert (await _get(client, ws))["mode"] == "level"  # 凍結版本讀得到、沒被改


async def test_explicit_worksheet_can_be_published(client):
    """explicit 模式沒有 R1–R9：PUT 之後 level 驗證恆通過，核准 gate 放行。"""
    rows = [_gm(1), _gm(2)]
    ws = await _new_ws(client, rows)
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g, edges=[_edge(rows[1]["id"], rows[0]["id"])]))
    assert r.status_code == 200, r.text
    v = await client.post(f"/api/v2/worksheets/{ws}/level/validate")
    assert v.status_code == 200 and v.json()["valid"] is True
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200


# ── layout ──

async def test_layout_saved_without_revision_bump_or_hash_change(client):
    ws = await _new_ws(client, [_gm(1)])
    before = (await client.get(f"/api/v2/worksheets/{ws}")).json()
    layout = {"cards": {"cub1": {"x": 10.5, "y": -20}, f"row:{uuid.uuid4()}": {"x": 0, "y": 0}}}
    r = await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": layout})
    assert r.status_code == 200, r.text
    assert r.json()["layout"]["cards"]["cub1"] == {"x": 10.5, "y": -20.0}
    after = (await client.get(f"/api/v2/worksheets/{ws}")).json()
    assert (after["revision_no"], after["content_hash"]) == (before["revision_no"], before["content_hash"])
    assert (await _get(client, ws))["layout"]["cards"]["cub1"]["x"] == 10.5


async def test_layout_validation_and_permission(client):
    ws = await _new_ws(client, [_gm(1)])
    bad = await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": {"cards": {"k": {"x": 1e12, "y": 0}}}})
    assert bad.status_code == 422
    viewer = await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": {"cards": {}}},
                              headers={"X-Username": "viewer_user"})
    assert viewer.status_code == 404  # Q2 改判：守門先於角色門檻
    assert (await client.put(f"/api/v2/worksheets/{uuid.uuid4()}/precedence/layout",
                             json={"layout": {"cards": {}}})).status_code == 404


# ── 整份存檔、另存新檔 ──

async def _explicit_ws(client):
    rows = [_gm(1), _gm(2), _gm(3), _gm(4)]
    ws = await _new_ws(client, rows)
    ids = [r["id"] for r in rows]
    g = await _get(client, ws)
    body = _put_body(
        g, edges=[_edge(ids[1], ids[0]), _edge(ids[2], ids[0]), _edge(ids[3], ids[1]), _edge(ids[3], ids[2])],
        groups=[{"key": "cub1", "members": [ids[1], ids[2]]}],
        atomics=[{"key": "wcub1", "group": "cub1", "members": [ids[1]]}])
    r = await _put(client, ws, body)
    assert r.status_code == 200, r.text
    return ws, rows, ids


async def test_worksheet_save_keeps_edges_and_groups_even_if_frontend_sends_other_level(client):
    ws, rows, ids = await _explicit_ws(client)
    before = await _get(client, ws)
    # 前端整份存檔：改一列的字、而且帶著舊式的 level／countersignature（不該蓋掉 group）；刪掉第 3 列、新增第 5 列
    body_rows = [
        _gm(1, {"ascription": "main", "level": "9", "countersignature": "cub77"}, rid=ids[0]),
        _gm(2, {"worker_cub": "wcub9"}, rid=ids[1]),
        _gm(4, None, rid=ids[3]),
        _gm(5),
    ]
    body_rows[0]["narrative"] = "改過的字"
    r = await client.put(f"/api/v2/worksheets/{ws}", json={"rows": body_rows, "base_revision": before["revision_no"]})
    assert r.status_code == 200, r.text
    after = await _get(client, ws)
    assert after["mode"] == "explicit"
    assert {(e["wi_row_id"], e["pred_wi_row_id"]) for e in after["edges"]} == {(ids[1], ids[0]), (ids[3], ids[1])}  # 含第 3 列的線已清
    assert after["groups"] == [{"key": "cub1", "members": [ids[1]]}]
    assert after["atomics"] == [{"key": "wcub1", "group": "cub1", "members": [ids[1]], "mixed_groups": False}]
    saved = (await client.get(f"/api/v2/worksheets/{ws}")).json()["rows"]
    new_row = next(x for x in saved if x["wi_row_id"] == body_rows[3]["id"])
    assert new_row["level"]["countersignature"] is None and new_row["lb_tags"]["worker_cub"] is None
    assert all(x["level"]["level"] is None for x in saved)


async def test_clone_copies_edges_groups_mode_and_layout(client):
    ws, _rows, ids = await _explicit_ws(client)
    layout = {"cards": {"cub1": {"x": 1, "y": 2}, f"row:{ids[0]}": {"x": 3, "y": 4}, f"row:{ids[3]}": {"x": 5, "y": 6}}}
    assert (await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": layout})).status_code == 200
    src = await _get(client, ws)
    new = (await client.post(f"/api/v2/worksheets/{ws}/clone")).json()["new_worksheet_id"]
    dst = await _get(client, new)
    new_ids = {r["wi_row_id"]: r["wi_row_id"] for r in (await client.get(f"/api/v2/worksheets/{new}")).json()["rows"]}
    assert dst["mode"] == "explicit" and dst["revision_no"] == 1
    assert len(dst["edges"]) == len(src["edges"]) == 4
    assert set(new_ids).isdisjoint(ids)  # 新列新 id
    for e in dst["edges"]:
        assert e["wi_row_id"] in new_ids and e["pred_wi_row_id"] in new_ids
    # 線的形狀（以 seq 對應）相同
    seq = {r["wi_row_id"]: r["seq_no"] for r in (await client.get(f"/api/v2/worksheets/{ws}")).json()["rows"]}
    seq_new = {r["wi_row_id"]: r["seq_no"] for r in (await client.get(f"/api/v2/worksheets/{new}")).json()["rows"]}
    assert {(seq[e["wi_row_id"]], seq[e["pred_wi_row_id"]]) for e in src["edges"]} == {
        (seq_new[e["wi_row_id"]], seq_new[e["pred_wi_row_id"]]) for e in dst["edges"]}
    assert [g["key"] for g in dst["groups"]] == ["cub1"] and [a["key"] for a in dst["atomics"]] == ["wcub1"]
    keys = set(dst["layout"]["cards"])
    assert "cub1" in keys and len(keys) == 3 and not keys & {f"row:{i}" for i in ids}
    assert all(k == "cub1" or k.removeprefix("row:") in new_ids for k in keys)
    # 原版沒被動到
    assert await _get(client, ws) == src


async def test_clone_of_level_worksheet_stays_level(client):
    ws = await _new_ws(client, _four_level_rows())
    new = (await client.post(f"/api/v2/worksheets/{ws}/clone")).json()["new_worksheet_id"]
    assert (await _get(client, new))["mode"] == "level"


# ── 匯出 ──

def _csv_rows(text: str) -> list[dict]:
    import csv
    import io

    return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))


async def test_explicit_export_uses_the_lines_and_group_numbers(client):
    ws, rows, ids = await _explicit_ws(client)
    r = await client.get(f"/api/v2/worksheets/{ws}/export/lb-csv")
    assert r.status_code == 200, r.text
    tasks = _csv_rows(r.text)
    by_src = {t["source_wi_row_id"]: t for t in tasks}
    tid = {k: v["task_id"] for k, v in by_src.items()}
    assert by_src[ids[0]]["predecessors"] == ""
    assert by_src[ids[1]]["predecessors"] == tid[ids[0]] and by_src[ids[2]]["predecessors"] == tid[ids[0]]  # 多分支
    assert sorted(by_src[ids[3]]["predecessors"].split(",")) == sorted([tid[ids[1]], tid[ids[2]]])
    assert (by_src[ids[1]]["group"], by_src[ids[1]]["atomic_group"]) == ("1", "1")
    assert by_src[ids[2]]["group"] == "1" and by_src[ids[2]]["atomic_group"] == ""
    assert by_src[ids[0]]["group"] == ""


async def test_level_to_explicit_conversion_keeps_csv_identical(client):
    """同一份資料：level 模式匯出 ＝ 取 GET 推導的線原樣 PUT 之後的匯出。"""
    ws = await _new_ws(client, _four_level_rows())
    before = await client.get(f"/api/v2/worksheets/{ws}/export/lb-csv")
    assert before.status_code == 200, before.text
    assert (await _put(client, ws, _put_body(await _get(client, ws)))).status_code == 200
    after = await client.get(f"/api/v2/worksheets/{ws}/export/lb-csv")
    assert after.status_code == 200 and after.text == before.text


async def test_explicit_preview_report_equals_saved_report(client):
    ws, rows, ids = await _explicit_ws(client)
    saved = (await client.get(f"/api/v2/worksheets/{ws}/export/lb-report?include_tasks=1")).json()
    prev = (await client.post(f"/api/v2/worksheets/{ws}/export/lb-report/preview?include_tasks=1", json={"rows": rows})).json()
    for k in ("errors", "warnings", "tasks_out", "groups", "atomic_groups", "tasks"):
        assert prev[k] == saved[k], k


async def test_explicit_cycle_in_data_is_reported_not_crashed(client, db_session):
    """PUT 擋環；若資料被直接改出環（例如手動 SQL），匯出報告回 E_TASK_GRAPH_INVALID，不是 500。"""
    from sqlalchemy import text as sql

    ws, _rows, ids = await _explicit_ws(client)
    await db_session.execute(sql(
        "insert into wi_row_predecessors (worksheet_id, wi_row_id, pred_wi_row_id) values (:w, :a, :b)"),
        {"w": ws, "a": ids[0], "b": ids[3]})
    rep = (await client.get(f"/api/v2/worksheets/{ws}/export/lb-report")).json()
    assert any(e["code"] == "E_TASK_GRAPH_INVALID" and e["params"].get("reason") == "cycle" for e in rep["errors"])


async def test_explicit_excel_export_still_works(client):
    ws, _rows, _ids = await _explicit_ws(client)
    r = await client.get(f"/api/v2/worksheets/{ws}/export/excel")
    assert r.status_code == 200 and r.content[:2] == b"PK"


# ── 審查修正（2026-12-24）──

async def test_layout_with_unknown_key_shape_is_422(client):
    ws = await _new_ws(client, [_gm(1)])
    for key in ("k", "cub1\n", "cub12345", "row:not-a-uuid", "__proto__"):
        r = await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": {"cards": {key: {"x": 0, "y": 0}}}})
        assert r.status_code == 422, (key, r.text)
    ok = await client.put(f"/api/v2/worksheets/{ws}/precedence/layout",
                          json={"layout": {"cards": {"cub1": {"x": 0, "y": 0}, "wcub2": {"x": 1, "y": 1}}}})
    assert ok.status_code == 200, ok.text


async def test_put_rejects_oversized_key_and_out_of_range_revision(client):
    ws = await _new_ws(client, [_gm(1)])
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g, groups=[{"key": "cub1234567890123", "members": []}]))
    assert r.status_code == 422
    r = await _put(client, ws, _put_body(g, expected_revision_no=2_147_483_648))
    assert r.status_code == 422  # 不是資料庫層的 500
    r = await _put(client, ws, _put_body(g, groups=[{"key": "cub1\n", "members": []}]))
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_GROUP_INVALID"


async def test_stale_revision_wins_over_graph_errors(client):
    """先 CAS 再驗圖：版本過期又帶壞圖，回 409（不是 422）；沒寫入、revision 沒被 bump。"""
    rows = [_gm(1), _gm(2)]
    ws = await _new_ws(client, rows)
    ids = [r["id"] for r in rows]
    g = await _get(client, ws)
    bad = _put_body(g, expected_revision_no=g["revision_no"] + 3, edges=[_edge(ids[0], ids[1]), _edge(ids[1], ids[0])])
    r = await _put(client, ws, bad)
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "WORKSHEET_REVISION_CONFLICT"
    fresh = _put_body(g, edges=[_edge(ids[0], ids[1]), _edge(ids[1], ids[0])])
    r = await _put(client, ws, fresh)
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_CYCLE"
    assert (await _get(client, ws))["revision_no"] == g["revision_no"]  # 驗圖失敗，transaction 回滾


async def test_frozen_error_has_fixed_message_and_status_detail(client):
    ws = await _new_ws(client, [_gm(1), _gm(2)])
    g = await _get(client, ws)
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200
    for r in (await _put(client, ws, _put_body(g)),
              await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": {"cards": {}}})):
        err = r.json()["error"]
        assert r.status_code == 409 and err["detail"]["code"] == "CONFLICT"
        assert err["detail"]["status"] == "approved"
        assert "approved" not in err["message"]  # 訊息固定，不夾內部狀態字串


async def test_layout_save_is_audited_with_card_count(client, db_session):
    from sqlalchemy import text as sql

    ws = await _new_ws(client, [_gm(1)])
    layout = {"cards": {"cub1": {"x": 1, "y": 2}, "cub2": {"x": 3, "y": 4}, f"row:{uuid.uuid4()}": {"x": 5, "y": 6}}}
    assert (await client.put(f"/api/v2/worksheets/{ws}/precedence/layout", json={"layout": layout})).status_code == 200
    row = (await db_session.execute(sql(
        "select payload from workflow_audit_log where action='precedence_layout_save' and entity_id="
        "(select process_version_id from most_worksheets where id=:w)"), {"w": ws})).one()
    assert row.payload["cards"] == 3 and row.payload["worksheet_id"] == ws


async def test_clone_survives_corrupt_layout_and_get_returns_none(client, db_session):
    """舊資料或手改 DB 留下壞 key：GET 回 layout=None（不 500）；另存新檔略過壞 key（不 500）。"""
    import json

    from sqlalchemy import text as sql

    ws, _rows, ids = await _explicit_ws(client)
    bad = {"cards": {"cub1": {"x": 1, "y": 2}, "row:not-a-uuid": {"x": 3, "y": 4}, f"row:{ids[0]}": {"x": 5, "y": 6}}}
    await db_session.execute(sql("update most_worksheets set precedence_layout = cast(:l as jsonb) where id=:w"),
                             {"l": json.dumps(bad), "w": ws})
    assert (await _get(client, ws))["layout"] is None  # 整份不合 schema → None
    cl = await client.post(f"/api/v2/worksheets/{ws}/clone")
    assert cl.status_code in (200, 201), cl.text
    new = cl.json()["new_worksheet_id"]
    layout = (await db_session.execute(sql("select precedence_layout from most_worksheets where id=:w"), {"w": new})).scalar_one()
    keys = set(layout["cards"])
    assert "row:not-a-uuid" not in keys and "cub1" in keys and f"row:{ids[0]}" not in keys and len(keys) == 2


# ── 核准 gate：explicit 工時表核准時重驗 DB 裡的線與 group／atomic ──

async def test_publish_blocks_explicit_worksheet_with_cycle_in_data(client, db_session):
    from sqlalchemy import text as sql

    ws, _rows, ids = await _explicit_ws(client)
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    await db_session.execute(sql(
        "insert into wi_row_predecessors (worksheet_id, wi_row_id, pred_wi_row_id) values (:w, :a, :b)"),
        {"w": ws, "a": ids[0], "b": ids[3]})  # 繞過 API 弄出環：4 等 2、3 等 1，再讓 1 等 4
    r = await client.post(f"/api/v2/worksheets/{ws}/publish")
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "PRECEDENCE_CYCLE", r.text
    assert (await client.get(f"/api/v2/worksheets/{ws}")).json()["status"] == "draft"


async def test_publish_blocks_explicit_atomic_across_groups_in_data(client, db_session):
    from sqlalchemy import text as sql

    ws, _rows, ids = await _explicit_ws(client)
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    # wcub1 原本只有 ids[1]（在 cub1）；把 ids[0]（沒有 group）也加進 wcub1
    await db_session.execute(sql("update level_entries set worker_cub='wcub1' where wi_row_id=:r"), {"r": ids[0]})
    r = await client.post(f"/api/v2/worksheets/{ws}/publish")
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "ATOMIC_CROSS_GROUP", r.text


async def test_publish_allows_clean_explicit_worksheet_with_extra_lines(client):
    """成對對照：多餘的線、沒有 group 的動作都合法，gate 不擋。"""
    ws, _rows, ids = await _explicit_ws(client)
    g = await _get(client, ws)
    r = await _put(client, ws, _put_body(g, edges=[*g["edges"], _edge(ids[3], ids[0])]))  # 4 等 1：多餘的線
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200


# ── 新增列（from-module、匯入）不動既有的線與 group ──

async def test_from_module_on_explicit_worksheet_keeps_lines_and_groups(client):
    ws, _rows, ids = await _explicit_ws(client)
    before = await _get(client, ws)
    rs = await client.get("/api/v2/rule-sets")
    items = rs.json() if isinstance(rs.json(), list) else rs.json().get("items", [])
    rs_id = next((it["id"] for it in items if it.get("code") == "MINIMOST_FACTORY_V2"), None)
    if rs_id is None:
        pytest.skip("DB 無 MINIMOST_FACTORY_V2")
    mid = (await client.post("/api/v2/motion-modules", json={
        "name_zh": f"模組-{uuid.uuid4().hex[:6]}", "category": "action", "scope": "global"})).json()["id"]
    row = {"hand": "RH", "frequency": 1, "vocab_refs": {"object_vocab_id": OBJ},
           "cycle": {"seq": "GM", "rule_set_code": "MINIMOST_FACTORY_V2", "a0": {"reach_cm": 20},
                     "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 25}, "p5": {"p_base_code": "p_place_none"}}}
    pub = await client.post(f"/api/v2/motion-modules/{mid}/publish", json={"rule_set_id": rs_id, "rows": [row]})
    assert pub.status_code == 201, pub.text
    inst = await client.post(f"/api/v2/worksheets/{ws}/rows/from-module", json={"module_id": mid})
    assert inst.status_code == 201, inst.text
    new_id = inst.json()["new_rows"][0]["wi_row_id"]
    after = await _get(client, ws)
    assert after["mode"] == "explicit"
    assert after["edges"] == before["edges"] and len(after["edges"]) == 4
    assert [(g["key"], g["members"]) for g in after["groups"]] == [(g["key"], g["members"]) for g in before["groups"]]
    assert after["atomics"] == before["atomics"]
    # 新列不屬於任何 group、不在任何線上；要靠 PUT precedence 放進去
    assert all(new_id not in g["members"] for g in after["groups"])
    assert all(new_id not in (e["wi_row_id"], e["pred_wi_row_id"]) for e in after["edges"])
