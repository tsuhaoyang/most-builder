"""Howard 2027-01-02 裁決第 1、3 題與同批修正（真 DB＋真 app）。

- 核准：物件區域搬動後，系統算出（confirmed）的列還是舊距離 → 409 DISTANCE_OUTDATED，列出哪幾列；直接打 API 一樣擋。
  人標「手動」「此動作無距離」的列、物件沒歸區、沒有工作站設置 → 不擋。
- Excel：最後多一欄小計（單次 × 次數，SIMO 為 0），既有欄位的名稱與位置不動；LB CSV 不變。
- 次數：0、負數、太大、非數字、超過三位小數 → 422；小數可用；超過上限的舊資料照樣讀得回來、算得了距離。
- 已寫入的列距離有值、只是狀態沒標 → 原因是 not_marked。
"""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import text
from test_distance_suggestions import Station, _apply, _compute, _err, _save

pytestmark = pytest.mark.integration


async def _move(client, st: Station, vocab, zone) -> None:
    r = await client.put(f"/api/v2/worksheets/{st.ws.id}/object-zones",
                         json={"items": [{"vocab_item_id": str(vocab.id), "zone_id": str(zone.id) if zone else None}]})
    assert r.status_code == 200, r.text


async def _publish(client, ws_id):
    v = await client.post(f"/api/v2/worksheets/{ws_id}/level/validate")
    assert v.status_code == 200 and v.json()["valid"] is True, v.text
    return await client.post(f"/api/v2/worksheets/{ws_id}/publish")


async def _applied(client, db_session, n: int = 2, **extra) -> tuple[Station, list[dict], int]:
    """n 列都由系統算出並套用（confirmed）。回（站, 列, revision）。"""
    st = await Station().build(db_session, operator=(0.0, 0.0, 110.0))
    rows = [st.gm(i, frm=st.v_bin, to=st.v_fixture, **extra) for i in range(1, n + 1)]
    saved = await _save(client, st.ws.id, rows, 1)
    await _compute(client, st.ws.id)
    r = await _apply(client, st.ws.id, [x["id"] for x in rows], saved["revision_no"])
    assert r.status_code == 200, r.text
    assert {x["distance_status"] for x in r.json()["rows"]} == {"confirmed"}
    return st, rows, r.json()["revision_no"]


async def _mark(db_session, row_id: str, status: str | None) -> None:
    await db_session.execute(text("UPDATE wi_rows SET distance_status = :s WHERE id = :i"), {"s": status, "i": uuid.UUID(row_id)})
    await db_session.commit()


async def test_approval_is_blocked_while_rows_keep_the_distance_of_the_old_zone(client, db_session):
    st, rows, _rev = await _applied(client, db_session)
    await _mark(db_session, rows[0]["id"], "manual")
    await _move(client, st, st.v_bin, st.z_fixture)
    r = await _publish(client, st.ws.id)
    assert r.status_code == 409, r.text
    err = _err(r)
    assert err["code"] == "DISTANCE_OUTDATED"
    assert err["detail"] == {"code": "DISTANCE_OUTDATED", "outdated_count": 1, "rows": [{"wi_row_id": rows[1]["id"], "seq_no": 2}]}, "只列系統算的那一列"
    assert (await client.get(f"/api/v2/worksheets/{st.ws.id}")).json()["status"] == "draft"

    # 重新計算並套用 → 可以核准
    await _compute(client, st.ws.id)
    rev = (await client.get(f"/api/v2/worksheets/{st.ws.id}")).json()["revision_no"]
    assert (await _apply(client, st.ws.id, [rows[1]["id"]], rev)).status_code == 200
    assert (await _publish(client, st.ws.id)).status_code == 200


@pytest.mark.parametrize("status", ["manual", "not_applicable"])
async def test_values_a_person_accepted_are_not_blocked_by_a_move(client, db_session, status):
    st, rows, _rev = await _applied(client, db_session)
    for x in rows:
        await _mark(db_session, x["id"], status)
    await _move(client, st, st.v_bin, st.z_fixture)
    assert (await _publish(client, st.ws.id)).status_code == 200


async def test_moving_away_and_back_does_not_block(client, db_session):
    st, _rows, _rev = await _applied(client, db_session)
    await _move(client, st, st.v_bin, st.z_fixture)
    await _move(client, st, st.v_bin, st.z_bin)
    assert (await _publish(client, st.ws.id)).status_code == 200


async def test_a_move_that_the_system_cannot_fill_in_is_blocked_too(client, db_session):
    """搬到料車後，返回超過 70 cm 要 IE 裁決：舊距離一樣不對。"""
    st, rows, _rev = await _applied(client, db_session, 1)
    await _move(client, st, st.v_fixture, st.z_cart)
    err = _err(await _publish(client, st.ws.id))
    assert (err["code"], [x["wi_row_id"] for x in err["detail"]["rows"]]) == ("DISTANCE_OUTDATED", [rows[0]["id"]])


async def test_an_object_without_a_zone_only_reminds(client, db_session):
    """裁決 1(d)：物件沒歸區只提醒。沒有依據可比，不說它是舊距離。"""
    st, _rows, _rev = await _applied(client, db_session, 1)
    await db_session.execute(text("DELETE FROM sku_object_zones WHERE layout_version_id = :v"), {"v": st.layout.id})
    await db_session.commit()
    assert (await _publish(client, st.ws.id)).status_code == 200


async def test_controlled_move_distance_is_compared(client, db_session):
    st = await Station().build(db_session, operator=(0.0, 0.0, 110.0))
    row = st.cm(1, frm=st.v_bin, to=st.v_fixture)
    saved = await _save(client, st.ws.id, [row], 1)
    await _compute(client, st.ws.id)
    assert (await _apply(client, st.ws.id, [row["id"]], saved["revision_no"])).status_code == 200
    cyc = (await client.get(f"/api/v2/worksheets/{st.ws.id}")).json()["rows"][0]["cycle"]["slot_inputs"]
    cyc["m3"]["m_components"][0]["distance_cm"] += 7
    await db_session.execute(text("UPDATE most_cycles SET slot_inputs = CAST(:c AS jsonb) WHERE wi_row_id = :i"),
                             {"c": json.dumps(cyc), "i": uuid.UUID(row["id"])})
    await db_session.commit()
    assert _err(await _publish(client, st.ws.id))["code"] == "DISTANCE_OUTDATED"


HEADER = ["STEP", "SUB活動", "Key Parts", "HAND", "METHOD", "A", "B", "G", "A/M", "B/X", "P/I", "A", "Freq", "SIMO", "TMU",
          "主序Level", "角色", "群組", "巢狀母組", "組內序", "不可同站nb", "nb上限"]  # 對外的既有欄位：只能在後面加


async def test_excel_has_a_subtotal_column_at_the_end(client, db_session):
    from openpyxl import load_workbook

    st = await Station().build(db_session)
    rows = [st.gm(1), st.gm(2, frequency=2.5), st.gm(3, frequency=4, simo_group_id="SIMO-1")]
    saved = await _save(client, st.ws.id, rows, 1)
    sheet = load_workbook(io.BytesIO((await client.get(f"/api/v2/worksheets/{st.ws.id}/export/excel")).content)).active
    table = [[c.value for c in r] for r in sheet.iter_rows(min_row=4)]
    assert table[0] == [*HEADER, "小計"]
    tmu = table[1][14]
    assert tmu > 0 and [r[14] for r in table[1:]] == [tmu] * 3, "TMU 欄照舊是單次"
    assert [r[-1] for r in table[1:]] == [tmu, tmu * 2.5, 0]
    assert sum(r[-1] for r in table[1:]) == saved["total_tmu"], "小計加總＝合計"

    report = load_workbook(io.BytesIO((await client.get(f"/api/v2/worksheets/{st.ws.id}/export/report.xlsx")).content))["動作明細"]
    detail = [[c.value for c in r] for r in report.iter_rows()]
    assert detail[0] == ["序號", "說明", "序列模型", "頻率", "插槽明細", "步驟TMU", "正常秒(4位)", "標準秒(4位)", "SIMO組", "小計TMU"]
    assert [r[-1] for r in detail[1:]] == [tmu, tmu * 2.5, 0]


async def test_a_row_without_a_cycle_has_no_subtotal(client, db_session):
    from openpyxl import load_workbook

    st = await Station().build(db_session)
    rows = [st.gm(1), st.gm(2)]
    await _save(client, st.ws.id, rows, 1)
    await db_session.execute(text("DELETE FROM most_cycles WHERE wi_row_id = :i"), {"i": uuid.UUID(rows[1]["id"])})
    await db_session.commit()
    sheet = load_workbook(io.BytesIO((await client.get(f"/api/v2/worksheets/{st.ws.id}/export/excel")).content)).active
    table = [[c.value for c in r] for r in sheet.iter_rows(min_row=5)]
    assert table[0][-1] > 0 and table[1][14] is None and table[1][-1] is None, "沒有工時就留空，不寫 0"


async def test_the_rule_version_is_chosen_from_the_same_rows_as_the_computation(client, db_session, monkeypatch):
    """判斷 M 類型的規則版本取自第一列：要和計算用同一組列，不能只看「已確認」的列。"""
    from ddm_v2.services.v2 import distance_service as ds

    st, rows, _rev = await _applied(client, db_session)
    await _mark(db_session, rows[0]["id"], "manual")
    seen: list[int] = []
    real = ds.m_verb_kinds

    async def spy(session, cycles, ws):
        seen.append(len(cycles))
        return await real(session, cycles, ws)

    monkeypatch.setattr(ds, "m_verb_kinds", spy)
    assert (await _publish(client, st.ws.id)).status_code == 200
    assert len(seen) >= 2 and set(seen) == {2}


@pytest.mark.parametrize("bad", [0, -1, -0.5, 10_001, "abc", None, 0.0001, 1e-10, 1.2345])
async def test_a_bad_count_is_refused(client, db_session, bad):
    st = await Station().build(db_session)
    r = await client.put(f"/api/v2/worksheets/{st.ws.id}", json={"rows": [st.gm(1, frequency=bad)], "base_revision": 1})
    assert r.status_code == 422 and _err(r)["code"] == "VALIDATION_ERROR", r.text


async def test_an_infinite_count_is_refused(client, db_session):
    st = await Station().build(db_session)
    body = json.dumps({"rows": [st.gm(1, frequency=float("inf"))], "base_revision": 1}, default=str)
    r = await client.put(f"/api/v2/worksheets/{st.ws.id}", content=body, headers={"content-type": "application/json"})
    assert r.status_code == 422 and _err(r)["code"] == "VALIDATION_ERROR", r.text


@pytest.mark.parametrize("bad", [0, -2, 10_001, "abc", 0.0001, 1e-10, 1.2345])
async def test_drafts_follow_the_same_rule(client, db_session, bad):
    st = await Station().build(db_session)
    content = {"hand": "RH", "cycle": st.gm(1)["cycle"], "frequency": bad}
    r = await client.post(f"/api/v2/worksheets/{st.ws.id}/drafts", json={"items": [{"content": content}]})
    assert r.status_code == 422, r.text
    ok = await client.post(f"/api/v2/worksheets/{st.ws.id}/drafts", json={"items": [{"content": {**content, "frequency": 1.5}}]})
    assert ok.status_code in (200, 201), ok.text


async def test_a_count_may_be_a_fraction(client, db_session):
    st = await Station().build(db_session)
    out = await _save(client, st.ws.id, [st.gm(1, frequency=0.5)], 1)
    row = out["rows"][0]
    three = (await _save(client, st.ws.id, [{**st.gm(1, frequency=1.234)}], out["revision_no"]))["rows"][0]
    assert three["frequency"] == 1.234, "三位小數原樣存下"
    assert row["frequency"] == 0.5 and out["total_tmu"] == row["cycle"]["total_tmu"] * 0.5


async def test_an_old_row_over_the_limit_can_still_be_read_and_computed(client, db_session):
    st, rows, rev = await _applied(client, db_session, 1)
    await db_session.execute(text("UPDATE wi_rows SET frequency = 20000 WHERE id = :i"), {"i": uuid.UUID(rows[0]["id"])})
    await db_session.commit()
    r = await client.get(f"/api/v2/worksheets/{st.ws.id}")
    assert r.status_code == 200 and r.json()["rows"][0]["frequency"] == 20000
    await _compute(client, st.ws.id)
    r = await _apply(client, st.ws.id, [rows[0]["id"]], rev)
    assert r.status_code == 200 and r.json()["rows"][0]["frequency"] == 20000, r.text


async def test_a_written_row_with_distances_is_reported_as_not_marked(client, db_session):
    st, rows, _rev = await _applied(client, db_session, 1)
    await _mark(db_session, rows[0]["id"], None)
    await db_session.execute(text("UPDATE most_worksheets SET distance_check_required = true WHERE id = :i"), {"i": st.ws.id})
    await db_session.commit()
    (item,) = (await client.get(f"/api/v2/worksheets/{st.ws.id}/work-rows")).json()["items"]
    (issue,) = [i for i in item["issues"] if i["code"] == "distance_missing"]
    assert (issue["severity"], issue["detail"]) == ("block", {"reason": "not_marked"})
