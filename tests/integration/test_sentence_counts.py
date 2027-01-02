"""句子矩陣（`tests/_sentence_cases.py`）走一次完整流程：解析 → 提示 → 採用 → 確認寫入 → 工時表總 TMU。"""
from __future__ import annotations

import uuid

import pytest
from _sentence_cases import CASES, Case
from test_wi_drafts_parsed import (  # noqa: F401  （_reset_runtime 是 autouse fixture）
    PICK_GM,
    PLACE_GM,
    PUSH_CM,
    ROTATE_CM,
    SCREW_FIX_CM,
    _confirm_all,
    _ContentPort,
    _drafts,
    _install,
    _marks,
    _no_location,
    _reset_runtime,
    _seed_ws,
    _work,
)

from ddm_v2.models.v2.wi_draft import WiDraftRow

pytestmark = pytest.mark.integration

QUANTITY_HINTS = {"object_count", "repeat_suggestion", "pick_missing"}
ALIGN_GM = {**PLACE_GM, "slots": {**PLACE_GM["slots"], "s5": {"base": "p_place_none", "addon": []}}}
HOLD_GM = {**PICK_GM, "slots": {**PICK_GM["slots"], "s5_P": None, "s5": {"base": "p_hold", "addon": []}}}
MOTION = {"P": PICK_GM, "L": PICK_GM, "B": PICK_GM, "D": PLACE_GM, "A": ALIGN_GM, "H": HOLD_GM, "F": SCREW_FIX_CM,
          "R": ROTATE_CM, "M": PUSH_CM}
HAND = {"L": "LH", "B": "BH"}


def _motion(row: str, case: Case) -> dict:
    kind, name = row.split(" ", 1)
    return {**MOTION[kind], "object": None if name == "-" else name, **({"to": case.to} if kind in "DA" else {})}


async def _parse(client, db_session, case: Case):
    _install(_ContentPort({"motions": [_motion(r, case) for r in case.rows]}))
    ws, _ = await _seed_ws(db_session)
    r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence", json={"text": case.text + _marks(), "hand": "RH"})
    assert r.status_code == 201, r.text
    ids = [i["id"] for i in r.json()["items"]]
    for i, row in zip(ids, case.rows, strict=True):
        if row[0] in HAND:  # 解析時手別只用使用者輸入的；這裡代表人選了手
            d = await db_session.get(WiDraftRow, uuid.UUID(i))
            d.content = {**d.content, "hand": HAND[row[0]]}
    await db_session.commit()
    return ws, ids


def _hinted(work: dict, ids: list[str]) -> list[int]:
    by = {r["id"]: {i["code"] for i in r["issues"]} for r in work["items"]}
    return [n for n, i in enumerate(ids) if by[i] & QUANTITY_HINTS]


@pytest.mark.parametrize("case", [c for c in CASES if c.excel is None], ids=lambda c: c.id)
async def test_from_sentence_to_worksheet_time(client, db_session, case):
    ws, ids = await _parse(client, db_session, case)
    work = await _work(client, ws.id)
    plans = [r for r in work["items"] if r["object_count_plan"]]
    assert bool(plans) is case.adopt
    if case.adopt:
        (row,) = plans
        want = row["object_count_plan"]["changed"]
        r = await client.post(f"/api/v2/worksheets/{ws.id}/rows/{row['id']}/adopt-object-count", json={"expected_row_ids": want})
        assert r.status_code == 200, r.text
        work = await _work(client, ws.id)
    else:  # 不能採用：直接呼叫也不行，一列都不改
        r = await client.post(f"/api/v2/worksheets/{ws.id}/rows/{ids[0]}/adopt-object-count", json={"expected_row_ids": ids})
        assert r.status_code == 409, r.text
    drafts = {d["id"]: d["content"] for d in await _drafts(client, ws.id)}
    assert tuple(drafts[i]["frequency"] for i in ids) == case.freqs
    assert tuple(_hinted(work, ids)) == case.left
    if case.left:
        assert work["summary"]["review_rows"] + work["summary"]["blocked_rows"] >= 1, "算入待處理"
    await _no_location(db_session, ws.id)
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 200, "只提醒，不擋確認：" + r.text
    sheet = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()
    single = [(await client.post("/api/v2/minimost/calculate", json=drafts[i]["cycle"])).json()["total_tmu"] for i in ids]
    assert sheet["total_tmu"] == pytest.approx(sum(f * t for f, t in zip(case.freqs, single, strict=True)))
