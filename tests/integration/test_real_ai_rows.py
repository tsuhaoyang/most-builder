"""真實 ai_service 的列型（`tests/_real_ai_rows.py`）走完整流程：解析 → 草稿 → 提醒 → 採用。

環境變數 `REAL_ROWS_OUT` 有設時，把每句的結果寫成 JSON（改規則時對照前後用）。
"""
from __future__ import annotations

import json
import os
import uuid

import pytest
from _real_ai_rows import RUNS, RealRun, run_of
from test_wi_drafts_parsed import (  # noqa: F401  （_reset_runtime 是 autouse fixture）
    _bound_import,
    _ContentPort,
    _drafts,
    _install,
    _reset_runtime,
    _seed_ws,
    _tick_all,
    _work,
)

pytestmark = pytest.mark.integration


async def _replay(client, db_session, run: RealRun, **body):
    """回（工時表, 依序的列）；列＝草稿內容、快照、畫面的問題。"""
    from test_wi_drafts_parsed import _Port

    from ddm_v2.ai_integration.errors import AiServiceErrorKind

    _install(_ContentPort({"motions": run.motions}) if run.motions else _Port(fail=AiServiceErrorKind.UNREACHABLE))
    ws, rs = await _seed_ws(db_session)
    if run.quantity is not None:
        rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": run.text, "hand": run.hand, "quantity": run.quantity}])
        await _tick_all(client, rec.id, rs.code)
    else:
        r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence", json={"text": run.text, **body})
        assert r.status_code == 201, r.text
    return ws, await _rows(client, ws.id)


async def _rows(client, ws_id) -> list[dict]:
    drafts = {d["id"]: d for d in await _drafts(client, ws_id)}
    return [{**r, "draft": drafts[r["id"]], "content": drafts[r["id"]]["content"],
             "codes": {i["code"]: i["detail"] for i in r["issues"]}} for r in (await _work(client, ws_id))["items"]]


@pytest.mark.parametrize("run", RUNS, ids=lambda r: r.id)
async def test_every_real_sentence_is_read(client, db_session, run):
    """每一句都讀得出來、列數不變，次數只會是 1 或 Excel 的數量（不自動套用句中的數字）。"""
    ws, rows = await _replay(client, db_session, run)
    assert len(rows) == max(len(run.motions), 1)
    plans = [r["object_count_plan"] for r in rows if r["object_count_plan"]]
    if out := os.environ.get("REAL_ROWS_OUT"):
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": run.id, "adopt": [(p["n"], len(p["changed"])) for p in plans], "rows": [
                [r["content"]["hand"], r["content"]["frequency"], {k: v for k, v in r["codes"].items() if k not in ("object_not_zoned", "distance_missing", "compute_stale")},
                 (r["draft"]["parse_snapshot"].get("quantity") or {}).get("reason"),
                 {k: v["text"] for k, v in (r["draft"]["parse_snapshot"].get("objects") or {}).items()}] for r in rows]}, ensure_ascii=False) + "\n")
    assert all(r["content"]["frequency"] in (1, run.quantity) for r in rows)


ADOPTABLE = [("一次拿 4 個螺絲放到治具", None, 4), ("一次拿 4 個墊片放到治具", None, 4), ("一次拿 5 個墊片放到治具", 5, 5),
             ("一次拿 3 個螺絲放到治具", 1, 3), ("Pick up 4 screws at once and place on tray", None, 4)]


@pytest.mark.parametrize("text,excel,n", ADOPTABLE)
async def test_pick_and_place_written_as_one_row_can_be_adopted(client, db_session, text, excel, n):
    ws, (row,) = await _replay(client, db_session, run_of(text, excel))
    assert row["codes"]["object_count"]["advice"] == "adopt"
    plan = row["object_count_plan"]
    assert (plan["n"], plan["changed"], plan["kept"]) == (n, [row["id"]], [])
    r = await client.post(f"/api/v2/worksheets/{ws.id}/rows/{row['id']}/adopt-object-count", json={"expected_row_ids": plan["changed"]})
    assert r.status_code == 200, r.text
    (row,) = await _rows(client, ws.id)
    assert row["content"]["frequency"] == n and "object_count" not in row["codes"]


@pytest.mark.parametrize("run", [r for r in RUNS if (r.text, r.quantity) not in {(t, q) for t, q, _n in ADOPTABLE}], ids=lambda r: r.id)
async def test_every_other_real_sentence_is_not_adoptable(client, db_session, run):
    _ws, rows = await _replay(client, db_session, run)
    assert not any(r["object_count_plan"] for r in rows)
    if len(rows) == 1 and "object_count" in rows[0]["codes"]:
        assert rows[0]["codes"]["object_count"]["reason"] != "object", "只有一列時不說「看不出是哪一列」"


async def test_a_label_written_as_part_is_not_adoptable(client, db_session):
    """「拿墊片，一次拿 4 個標籤」AI 把標籤寫成「零件」：自行合成（盲測庫裡沒有這一句），列型照真實的拿放同列。"""
    gm = run_of("一次拿 4 個墊片放到治具").motions[0]
    run = RealRun("拿墊片，一次拿 4 個標籤放到治具", [{**gm, "object": "墊片"}, {**gm, "object": "零件"}], None, None)
    _ws, rows = await _replay(client, db_session, run)
    assert not any(r["object_count_plan"] for r in rows) and any("object_count" in r["codes"] for r in rows)


async def test_excel_quantity_waits_when_the_ai_did_not_choose_screw_fix(client, db_session):
    """AI 回 m_screw＋x_none：Excel 8 不乘整句；提醒先選「鎖附」。拿螺絲那列照舊 8 次，起子 1 次。"""
    ws, rows = await _replay(client, db_session, run_of("拿起子，拿螺絲，用起子鎖附螺絲，放回起子", 8))
    assert [r["content"]["frequency"] for r in rows] == [1, 8, 1, 1]
    fix = rows[2]
    assert fix["draft"]["parse_snapshot"]["quantity"]["reason"] == "screw_fix_unchosen" and "repeat_suggestion" not in fix["draft"]["parse_snapshot"]
    d = fix["codes"]["object_count"]
    assert (d["advice"], d["n"]) == ("choose_fix", 8)
    # 人選了「鎖附」：接著走鎖附列原本的提醒，設好重複次數才消失
    c = fix["content"]
    fixed = {**c, "cycle": {**c["cycle"], "x4": {"x_code": "x_screw_fix"}}}
    await _patch(client, fix["id"], fixed)
    assert (await _rows(client, ws.id))[2]["codes"]["object_count"]["advice"] in ("ask", "repeat")
    await _patch(client, fix["id"], {**fixed, "cycle": {**fixed["cycle"], "x4": {"x_code": "x_screw_fix", "repeat_count": 8}}})
    assert "object_count" not in (await _rows(client, ws.id))[2]["codes"]


async def test_lock_n_times_with_a_place_is_read(client, db_session):
    _ws, rows = await _replay(client, db_session, run_of("拿螺絲起子，拿螺絲，鎖附螺絲到機殼 8 次，放回螺絲起子"))
    assert (rows[2]["codes"]["object_count"]["advice"], rows[2]["codes"]["object_count"]["n"]) == ("choose_fix", 8)
    assert "object_count" in rows[1]["codes"] and "object_count" not in rows[0]["codes"] and "object_count" not in rows[3]["codes"]


async def _patch(client, draft_id, content) -> dict:
    r = await client.patch(f"/api/v2/worksheet-drafts/{draft_id}", json={"content": content})
    assert r.status_code == 200, r.text
    return r.json()


# ── 手別（ADR-037 D3）──

@pytest.mark.parametrize("text,hands", [
    ("左手拿 3 個把手放到機殼", ["LH", "LH"]), ("右手從料盒拿螺絲放到主板", ["RH"]), ("雙手抓握主板放到治具", ["BH"]),
    ("左手扶住機殼，右手鎖附螺絲", ["LH", "RH"]), ("左手扶住機殼，右手拿電動起子鎖附 2 顆螺絲，鎖完放回工具區", ["LH", "RH", None, None]),
    ("一次拿 4 個螺絲放到治具", [None]), ("拿起子鎖 4 顆螺絲，一手拿一個螺絲", [None] * 4),
])
async def test_the_hand_comes_from_the_sentence_when_nobody_chose_one(client, db_session, text, hands):
    _ws, rows = await _replay(client, db_session, run_of(text))
    assert [r["content"]["hand"] for r in rows] == hands
    said = any(w in text for w in ("左手", "右手", "一手"))
    for r in rows:
        code = None if r["content"]["hand"] else "hand_unclear" if said else "hand_missing"
        assert {c for c in r["codes"] if c.startswith("hand_")} == ({code} if code else set())


async def test_the_chosen_hand_wins_and_the_difference_is_pointed_out(client, db_session):
    ws, rows = await _replay(client, db_session, run_of("左手拿 3 個把手放到機殼"), hand="RH")
    assert [r["content"]["hand"] for r in rows] == ["RH", "RH"] and all("hand_differs" in r["codes"] for r in rows)
    assert rows[0]["codes"]["hand_differs"] == {"said": "LH", "hand": "RH"}
    url = f"/api/v2/worksheets/{ws.id}/rows/{rows[0]['id']}/dismiss-hint"
    assert (await client.post(url, json={"code": "hand_differs"})).json()["recorded"] is True
    assert (await client.post(url, json={"code": "hand_unclear"})).status_code == 409
    await _patch(client, rows[1]["id"], {**rows[1]["content"], "hand": "LH"})
    assert not any("hand_differs" in r["codes"] for r in await _rows(client, ws.id))


async def test_a_row_without_a_hand_can_be_written(client, db_session):
    """空手別不擋寫入；敘述不寫手，工時表那列照樣是空的，不會變成右手。"""
    from test_wi_drafts_parsed import _confirm_all, _no_location

    ws, _rows_ = await _replay(client, db_session, run_of("一次拿 4 個螺絲放到治具"))
    await _no_location(db_session, ws.id)
    assert (await _confirm_all(client, ws.id)).status_code == 200
    (row,) = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()["rows"]
    assert row["hand"] is None and "手" not in row["cycle"]["narrative"].split("「")[0]


# ── 名稱 ──

async def test_a_cut_off_tool_name_is_restored(client, db_session):
    _ws, rows = await _replay(client, db_session, run_of("拿起子，一次拿 8 顆螺絲到機殼鎖附"))
    assert rows[0]["draft"]["parse_snapshot"]["objects"]["object_vocab_id"]["text"] == "起子"


async def test_a_name_cut_across_two_words_is_left_empty(client, db_session):
    from sqlalchemy import text as sql

    ws, rows = await _replay(client, db_session, run_of("拿起子鎖 4 顆螺絲，一手拿一個螺絲"))
    hit = [r for r in rows if "name_fragment" in r["codes"]]
    assert hit and hit[0]["content"]["to_vocab_id"] is None and hit[0]["codes"]["name_fragment"] == {"fragments": {"to": "子鎖"}}
    assert (await db_session.execute(sql("SELECT count(*) FROM work_vocab_items WHERE name_zh IN ('子鎖','子')"))).scalar_one() == 0
    target = hit[0]["content"]["object_vocab_id"]
    await _patch(client, hit[0]["id"], {**hit[0]["content"], "to_vocab_id": target})
    assert "name_fragment" not in next(r for r in await _rows(client, ws.id) if r["id"] == hit[0]["id"])["codes"]


def test_ids_are_unique():
    assert len({r.id for r in RUNS}) == len(RUNS)


# ── 一次拿 N 個，AI 卻漏了拿的那一列 ──

async def test_a_missing_pick_row_stays_pointed_out_until_skipped(client, db_session):
    """「拿起子，一次拿 8 顆螺絲到機殼鎖附」沒有拿螺絲的列：改次數也不消失，按略過才消失。"""
    gm = run_of("拿起子，拿螺絲，用起子鎖附螺絲，放回起子", 8).motions
    run = RealRun("拿起子，一次拿 8 顆螺絲到機殼鎖附", [gm[0], gm[2]], None, None)
    ws, rows = await _replay(client, db_session, run)

    async def missing():
        return [(r["id"], r["codes"]["pick_missing"]) for r in await _rows(client, ws.id) if "pick_missing" in r["codes"]]

    ((row_id, detail),) = await missing()
    assert (detail["n"], detail["name"]) == (8, "螺絲")
    for r in rows:
        await _patch(client, r["id"], {**r["content"], "frequency": 8})
    assert len(await missing()) == 1, "改次數不是補列"
    r = await client.post(f"/api/v2/worksheets/{ws.id}/rows/{row_id}/dismiss-hint", json={"code": "pick_missing"})
    assert r.status_code == 200 and r.json()["recorded"] is True
    assert await missing() == []


@pytest.mark.parametrize("text", ["拿 2 支電動起子，放回 2 支電動起子", "放回 2 支電動起子"])
async def test_rows_of_the_counted_tool_are_not_multiplied_and_are_asked(client, db_session, text):
    """Excel 2、AI 回 2 列：不乘；寫了放回就請人確認，不帶數字、不給採用，按「略過」整句不再問。"""
    tool = [m for m in run_of("拿起電動起子，一次拿 3 顆螺絲鎖附到機殼，放回電動起子").motions if m["object"] == "電動起子"]
    ws, rows = await _replay(client, db_session, RealRun(text, tool, "RH", 2))
    assert [r["content"]["frequency"] for r in rows] == [1, 1] and not any(r["object_count_plan"] for r in rows)
    notes = [(i, r["codes"]["object_count"]) for i, r in enumerate(rows) if "object_count" in r["codes"]]
    assert [(i, d["advice"], d["n"]) for i, d in notes] == [(0, "ask_tool_rows", None)]
    assert (await _work(client, ws.id))["summary"]["review_rows"] + (await _work(client, ws.id))["summary"]["blocked_rows"] >= 1
    r = await client.post(f"/api/v2/worksheets/{ws.id}/rows/{rows[0]['id']}/dismiss-hint", json={"code": "object_count"})
    assert r.status_code == 200, r.text
    assert not any("object_count" in r["codes"] for r in await _rows(client, ws.id))


PRESS = {"hand": "RH", "seq_kind": "CM", "object": "按鈕", "from": None, "to": None, "component": None, "sub_activity": "按壓按鈕",
         "slots": {"s0_A": {"kind": "reach", "magnitude_cm": 20}, "s1_B": "b_none", "s2_G": "g_touch", "s3": "m_press", "s4": "x_none",
                   "s5": "i_none", "s6_A": {"kind": "return", "magnitude_cm": 0}}}


async def test_too_many_rows_for_one_motion_are_reported_until_the_total_is_right(client, db_session):
    """PR #132 盲測：按壓寫 2 次、AI 回 3 列。列型照真實 AI，句子自行合成。"""
    pick = {**run_of("一次拿 4 個墊片放到治具").motions[0], "object": "墊片"}
    ws, rows = await _replay(client, db_session, RealRun("拿 3 個墊片放到治具，按壓按鈕 2 次", [pick] * 3 + [PRESS] * 3, None, None))
    assert len(rows) == 6 and ["object_count" in r["codes"] for r in rows] == [False] * 3 + [True, False, False]
    d = rows[3]["codes"]["object_count"]
    assert (d["advice"], d["rows"], d["total"], d["evidence"]) == ("confirm", 3, 3, ["按壓按鈕 2 次"])
    r = await client.delete(f"/api/v2/worksheet-drafts/{rows[5]['id']}")
    assert r.status_code == 204, r.text
    assert not any("object_count" in r["codes"] for r in await _rows(client, ws.id))


@pytest.mark.parametrize("excel", [None, 4])
async def test_two_sources_are_reported(client, db_session, excel):
    """兩列來源不同：Excel 4 會預填成 4＋4，句子只說 4 個。"""
    pick = {**run_of("一次拿 4 個墊片放到治具").motions[0], "object": "墊片"}
    motions = [{**pick, "from": f} for f in ("左料盒", "右料盒")]
    _ws, rows = await _replay(client, db_session, RealRun("從左料盒和右料盒拿 4 個墊片放到治具", motions, None, excel))
    assert [r["content"]["frequency"] for r in rows] == [excel or 1] * 2
    assert any(r["codes"].get("object_count", {}).get("advice") == "confirm" for r in rows)


@pytest.mark.parametrize("simo", [False, True])
async def test_a_written_row_counts_unless_it_is_simo(client, db_session, simo):
    """同一句先寫入一列、還有一列草稿：合計 2 就不問；寫入的那列標了 SIMO（不計時間）就還差一次。"""
    from sqlalchemy import text as sql

    ws, rows = await _replay(client, db_session, RealRun("按壓按鈕 2 次", [PRESS] * 2, None, None))
    first, left = rows
    row = {"id": str(uuid.uuid4()), "seq_no": 1, "hand": "RH", "object_vocab_id": first["content"]["object_vocab_id"], "frequency": 1,
           "cycle": {**first["content"]["cycle"], "rule_set_code": "MINIMOST_FACTORY_V2"}, "simo_group_id": "S1" if simo else None}
    r = await client.put(f"/api/v2/worksheets/{ws.id}", json={"rows": [row], "base_revision": 1})
    assert r.status_code == 200, r.text
    await db_session.execute(sql("UPDATE wi_rows SET source_group_key = (SELECT group_key FROM wi_draft_rows WHERE id = :d) WHERE id = :i"),
                             {"d": uuid.UUID(first["id"]), "i": uuid.UUID(row["id"])})
    await db_session.commit()
    assert (await client.delete(f"/api/v2/worksheet-drafts/{first['id']}")).status_code == 204
    (item,) = [x for x in (await _work(client, ws.id))["items"] if x["id"] == left["id"]]
    assert ("object_count" in [i["code"] for i in item["issues"]]) is simo
