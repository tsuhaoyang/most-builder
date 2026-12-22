"""原話三欄（v2_0064；ADR-038 追記 2026-12-22）：真 DB＋真 app。

鎖住的事：
- 上傳的一句話拆成多個草稿：草稿列表與 work-rows 都帶原話、分組鍵、上傳檔列號；寫入工時表後三欄原樣進 wi_rows，
  work-rows 與工時表讀取（GET worksheet）都帶得出來。
- 單句輸入的原話存在 parse_snapshot.source_text，寫入後進 wi_rows（沒有列號）；人工新增沒有原話，三欄皆空。
- 整份存檔（PUT）不能改寫原話：既有列保留、前端夾帶的值被忽略、新列為空；content_hash 不受三欄影響。
- 另存新版複製三欄。
- 回填腳本：依草稿與 clone 血緣補回；只填 NULL、不覆蓋；重跑不再有變動。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from test_wi_drafts_parsed import (
    COMPLETE,
    GM_CYCLE,
    _backend_parsed,
    _confirm_all,
    _from_sentence,
    _import_row,
    _no_distance,
    _seed_ws,
)

from ddm_v2.models.v2.worksheet import WiRow
from ddm_v2.nlp.contracts import CycleDraft
from ddm_v2.services.v2.worksheet_revision import content_hash_from_read

pytestmark = pytest.mark.integration

SECOND = CycleDraft(action_id="a2", cycle=dict(GM_CYCLE), complete=True, engine_result={"total_tmu": 1}, narrative="第二個")
SENTENCE = "Scan Sled SN*6"


def _load_backfill():
    p = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "backfill_wi_row_source_text.py"
    spec = importlib.util.spec_from_file_location("_backfill_source_text", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _upload_group(db_session, *, description=SENTENCE, row_no=7):
    ws, rs = await _seed_ws(db_session)
    ws_id = ws.id  # commit 之後 ORM 物件會過期，先把 id 記下來
    _rec, row = await _import_row(db_session, ws_id, description=description)
    row_id = row.id
    await db_session.execute(text("UPDATE import_rows SET source_row_no=:n WHERE id=:i"), {"n": row_no, "i": row_id})
    await db_session.commit()
    await db_session.refresh(row)
    await _backend_parsed(db_session, ws_id, [COMPLETE, SECOND], ai_status="rule_based", import_row=row)
    return SimpleNamespace(id=ws_id), rs, SimpleNamespace(id=row_id)


async def _work_rows(client, ws_id) -> list[dict]:
    r = await client.get(f"/api/v2/worksheets/{ws_id}/work-rows")
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _committed_upload(client, db_session, **kw):
    ws, rs, row = await _upload_group(db_session, **kw)
    await _no_distance(db_session, ws.id)
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 200, r.text
    return ws, rs, row


async def test_uploaded_sentence_is_shown_on_drafts_and_survives_the_write(client, db_session):
    ws, _rs, _row = await _upload_group(db_session)

    lst = (await client.get(f"/api/v2/worksheets/{ws.id}/drafts")).json()["items"]
    assert len(lst) == 2 and lst[0]["group_key"] == lst[1]["group_key"]
    gk = lst[0]["group_key"]
    assert [(d["source_text"], d["source_row_no"]) for d in lst] == [(SENTENCE, 7)] * 2

    items = await _work_rows(client, ws.id)
    assert {i["source_text"] for i in items} == {SENTENCE} and {i["source_row_no"] for i in items} == {7}
    assert {i["source_group_key"] for i in items} == {gk}

    await _no_distance(db_session, ws.id)
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 200, r.text
    assert {c["source_text"] for c in r.json()["committed"]} == {SENTENCE}

    written = await _work_rows(client, ws.id)
    assert [i["kind"] for i in written] == ["row", "row"]
    assert {(i["source_text"], i["source_group_key"], i["source_row_no"]) for i in written} == {
        (SENTENCE, gk, 7)}

    db_session.expire_all()
    rows = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all()
    assert len(rows) == 2 and {(r_.source_text, r_.source_row_no) for r_ in rows} == {(SENTENCE, 7)}

    read = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()
    assert {(r_["source_text"], r_["source_row_no"]) for r_ in read["rows"]} == {(SENTENCE, 7)}


async def test_draft_keeps_the_parsed_sentence_when_the_import_row_is_edited_or_gone(client, db_session):
    ws, _rs, row = await _upload_group(db_session, description="  Top cover  ", row_no=3)
    assert {i["source_text"] for i in await _work_rows(client, ws.id)} == {"Top cover"}  # 去頭尾空白
    # 匯入列的 description 事後被改：草稿仍顯示解析當下的句子，列號照匯入列
    await db_session.execute(text(
        "UPDATE import_rows SET normalized_data = jsonb_set(COALESCE(normalized_data, '{}'::jsonb), '{description}', "
        "'\"Changed later\"'), raw_data = jsonb_set(COALESCE(raw_data, '{}'::jsonb), '{description}', '\"Changed later\"'), "
        "source_row_no = 9 WHERE id=:i"), {"i": row.id})
    await db_session.commit()
    items = await _work_rows(client, ws.id)
    assert {(i["source_text"], i["source_row_no"]) for i in items} == {("Top cover", 9)}
    drafts = (await client.get(f"/api/v2/worksheets/{ws.id}/drafts")).json()["items"]
    assert {d["source_text"] for d in drafts} == {"Top cover"}
    # 匯入列被刪（import_row_id SET NULL）：原話不變；列號沒有了
    await db_session.execute(text("DELETE FROM import_rows WHERE id=:i"), {"i": row.id})
    await db_session.commit()
    items = await _work_rows(client, ws.id)
    assert {(i["source_text"], i["source_row_no"]) for i in items} == {("Top cover", None)}


async def test_single_sentence_input_keeps_the_typed_sentence(client, db_session):
    ws, _ = await _seed_ws(db_session)
    ws = SimpleNamespace(id=ws.id)
    r = await _from_sentence(client, ws.id, hand="RH")
    assert r.status_code == 201, r.text
    items = r.json()["items"]
    typed = items[0]["parse_snapshot"]["source_text"]
    assert typed and all(d["source_text"] == typed and d["source_row_no"] is None for d in items)
    rows = await _work_rows(client, ws.id)
    assert {i["source_text"] for i in rows} == {typed} and len({i["source_group_key"] for i in rows}) == 1
    for d in items:  # 規則解析的列不完整：補上格位（人補過才能寫入）；原話留在 parse_snapshot，不受影響
        p = await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": {
            "hand": "RH", "frequency": 1, "narrative": "補", "cycle": GM_CYCLE}})
        assert p.status_code == 200, p.text
        assert p.json()["source_text"] == typed
    await _no_distance(db_session, ws.id)
    c = await _confirm_all(client, ws.id)
    assert c.status_code == 200, c.text
    written = await _work_rows(client, ws.id)
    assert {(i["source_text"], i["source_row_no"]) for i in written} == {(typed, None)}


async def test_manual_rows_have_no_source_text(client, db_session):
    ws, _ = await _seed_ws(db_session)
    ws = SimpleNamespace(id=ws.id)
    r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts", json={"items": [
        {"content": {"hand": "RH", "frequency": 1, "narrative": "手動", "cycle": GM_CYCLE}, "group_key": "same"},
        {"content": {"hand": "RH", "frequency": 1, "narrative": "手動二", "cycle": GM_CYCLE}, "group_key": "same"}]})
    assert r.status_code == 201, r.text
    assert {(d["source_text"], d["source_row_no"]) for d in r.json()["items"]} == {(None, None)}
    rows = await _work_rows(client, ws.id)
    assert {(i["source_text"], i["source_group_key"], i["source_row_no"]) for i in rows} == {(None, None, None)}
    await _no_distance(db_session, ws.id)
    assert (await _confirm_all(client, ws.id)).status_code == 200
    written = await _work_rows(client, ws.id)
    assert {(i["source_text"], i["source_group_key"], i["source_row_no"]) for i in written} == {(None, None, None)}


def _put_rows(read: dict, *, extra: dict | None = None) -> list[dict]:
    return [{"id": r["wi_row_id"], "seq_no": r["seq_no"], "hand": r["hand"], "frequency": r["frequency"],
             "narrative": r["cycle"]["narrative"], "cycle": r["cycle"]["slot_inputs"],
             "wi_group": r["wi_group"], "distance_status": r["distance_status"], **(extra or {})}
            for r in read["rows"]]


async def test_whole_sheet_save_cannot_rewrite_the_original_sentence(client, db_session):
    ws, rs, _row = await _committed_upload(client, db_session)
    read = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()
    before_hash = read["content_hash"]
    rows = _put_rows(read, extra={"source_text": "HACK", "source_group_key": "HACK", "source_row_no": 99})
    new_id = str(uuid.uuid4())
    rows.append({**rows[0], "id": new_id, "seq_no": 3, "source_text": "HACK-NEW"})
    r = await client.put(f"/api/v2/worksheets/{ws.id}", json={"base_revision": read["revision_no"], "rows": rows})
    assert r.status_code == 200, r.text
    out = {x["wi_row_id"]: x for x in (await client.get(f"/api/v2/worksheets/{ws.id}")).json()["rows"]}
    old = [x for k, x in out.items() if k != new_id]
    assert len(old) == 2 and {(x["source_text"], x["source_row_no"]) for x in old} == {(SENTENCE, 7)}
    # 帶新 id 的列（含夾帶的 source_text）不繼承原話，也不是任何一句的成員
    assert out[new_id]["source_text"] is None and out[new_id]["source_group_key"] is None
    assert out[new_id]["source_row_no"] is None
    assert before_hash  # 新增一列內容會變；以下只看原話不影響雜湊
    # 原話不在 content_hash 內：同內容、不同原話 → 同一個雜湊
    a = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()
    b = {**a, "rows": [{**x, "source_text": "別的話", "source_group_key": "k", "source_row_no": 1} for x in a["rows"]]}
    assert content_hash_from_read(a) == content_hash_from_read(b) == a["content_hash"]


async def test_clone_copies_the_source_columns(client, db_session):
    ws, _rs, _row = await _committed_upload(client, db_session)
    gk = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()["rows"][0]["source_group_key"]
    assert gk
    r = await client.post(f"/api/v2/worksheets/{ws.id}/clone")
    assert r.status_code == 200, r.text
    new_ws = r.json()["new_worksheet_id"]
    read = (await client.get(f"/api/v2/worksheets/{new_ws}")).json()
    assert len(read["rows"]) == 2
    assert {(x["source_text"], x["source_group_key"], x["source_row_no"]) for x in read["rows"]} == {
        (SENTENCE, gk, 7)}
    # 另存的新版，再往下存檔仍保留
    r2 = await client.put(f"/api/v2/worksheets/{new_ws}", json={
        "base_revision": read["revision_no"], "rows": _put_rows(read)})
    assert r2.status_code == 200, r2.text
    read2 = (await client.get(f"/api/v2/worksheets/{new_ws}")).json()
    assert {x["source_text"] for x in read2["rows"]} == {SENTENCE}


async def test_backfill_restores_columns_from_drafts_then_clone_lineage_and_never_overwrites(client, db_session):
    mod = _load_backfill()
    ws, _rs, _row = await _committed_upload(client, db_session)
    gk = (await client.get(f"/api/v2/worksheets/{ws.id}")).json()["rows"][0]["source_group_key"]
    new_ws = (await client.post(f"/api/v2/worksheets/{ws.id}/clone")).json()["new_worksheet_id"]
    # 回到「加欄之前」的狀態：兩個版本的三欄都空；另外讓新版一列留著人填的值，確認不被蓋掉
    await db_session.execute(text(
        "UPDATE wi_rows SET source_text=NULL, source_group_key=NULL, source_row_no=NULL WHERE worksheet_id = ANY(:w)"),
        {"w": [ws.id, uuid.UUID(new_ws)]})
    kept = (await db_session.execute(text(
        "SELECT id FROM wi_rows WHERE worksheet_id=:w ORDER BY seq_no LIMIT 1"), {"w": uuid.UUID(new_ws)})).scalar_one()
    await db_session.execute(text("UPDATE wi_rows SET source_text='保留' WHERE id=:i"), {"i": kept})
    await db_session.commit()

    stats = await mod.backfill(db_session)
    assert stats["from_drafts"] >= 2 and stats["from_clone"] >= 1 and stats["clone_rounds"] >= 1
    await db_session.commit()
    db_session.expire_all()
    old = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all()
    assert {(r.source_text, r.source_group_key, r.source_row_no) for r in old} == {(SENTENCE, gk, 7)}
    new = {r.id: r for r in (await db_session.execute(
        select(WiRow).where(WiRow.worksheet_id == uuid.UUID(new_ws)))).scalars()}
    assert new[kept].source_text == "保留"  # 既有值不蓋
    assert new[kept].source_group_key == gk and new[kept].source_row_no == 7  # 空的欄位補上
    assert {r.source_text for i, r in new.items() if i != kept} == {SENTENCE}

    again = await mod.backfill(db_session)
    assert again["from_drafts"] == 0 and again["from_clone"] == 0
    await db_session.rollback()
