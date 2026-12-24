"""ADR-046：scripts/convert_precedence_to_explicit.py——level → explicit 轉換，逐份比對 LB 匯出前後相同。"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import uuid

import pytest
from _precedence_builders import _four_level_rows, _get, _gm, _new_ws
from sqlalchemy import text as sql

pytestmark = pytest.mark.integration


def _load_script():
    p = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "convert_precedence_to_explicit.py"
    spec = importlib.util.spec_from_file_location("_convert_precedence", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # @dataclass 要從 sys.modules 查模組
    spec.loader.exec_module(mod)
    return mod


def _csv_dicts(text: str) -> list[dict]:
    import csv
    import io

    return list(csv.DictReader(io.StringIO(text)))


async def _csv(client, ws: str):
    return await client.get(f"/api/v2/worksheets/{ws}/export/lb-csv")


async def test_converts_draft_with_identical_csv_and_keeps_groups(client, db_session):
    mod = _load_script()
    ws = await _new_ws(client, _four_level_rows())
    before = await _csv(client, ws)
    assert before.status_code == 200, before.text
    rev = (await client.get(f"/api/v2/worksheets/{ws}")).json()["revision_no"]
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert (o.result, o.csv_same, o.edges) == (mod.CONVERTED, True, 3)
    g = await _get(client, ws)
    assert g["mode"] == "explicit" and len(g["edges"]) == 3 and g["revision_no"] == rev
    assert [x["key"] for x in g["groups"]] == ["cub5"] and [x["key"] for x in g["atomics"]] == ["wcub3"]
    assert (await _csv(client, ws)).text == before.text
    # 草稿：核准 gate 找得到符合目前內容的 level 驗證紀錄
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200


async def test_converts_frozen_version_without_bumping_revision(client, db_session):
    mod = _load_script()
    ws = await _new_ws(client, _four_level_rows())
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200
    before = await _csv(client, ws)
    rev = (await client.get(f"/api/v2/worksheets/{ws}")).json()["revision_no"]
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert (o.result, o.version_status, o.csv_same) == (mod.CONVERTED, "approved", True)
    after = (await client.get(f"/api/v2/worksheets/{ws}")).json()
    assert after["precedence_mode"] == "explicit" and after["revision_no"] == rev and after["status"] == "approved"
    assert (await _csv(client, ws)).text == before.text


async def test_level_invalid_becomes_explicit_with_no_edges(client, db_session):
    mod = _load_script()
    ws = await _new_ws(client, [_gm(1, {"ascription": "main", "level": "1/3"}), _gm(2)])
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert (o.result, o.edges, o.csv_same) == (mod.LEVEL_INVALID, 0, None)
    g = await _get(client, ws)
    assert g["mode"] == "explicit" and g["edges"] == []


async def test_skips_worksheet_whose_export_would_change(client, db_session):
    """通用動作（General）帶了 sub 群組：level 模式匯出報 E_GENERAL_IN_GROUP；轉換會清掉 sub，匯出變了 → 不轉。"""
    mod = _load_script()
    general = _gm(1, {"ascription": "main", "level": "1", "countersignature": "sub1", "order": 1,
                      "is_general": True, "general_role": "take_unit"})
    ws = await _new_ws(client, [general, _gm(2)])
    before = (await client.get(f"/api/v2/worksheets/{ws}/export/lb-report")).json()
    assert any(e["code"] == "E_GENERAL_IN_GROUP" for e in before["errors"]), before["errors"]
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert (o.result, o.csv_same, o.edges) == (mod.SKIPPED, False, 0)
    assert (await _get(client, ws))["mode"] == "level"  # 整份回復
    cs = (await db_session.execute(sql("select countersignature from level_entries where wi_row_id=:r"),
                                   {"r": general["id"]})).scalar_one()
    assert cs == "sub1"


async def test_rerun_is_idempotent_and_only_selected_worksheet_is_touched(client, db_session):
    mod = _load_script()
    a = await _new_ws(client, _four_level_rows())
    b = await _new_ws(client, _four_level_rows())
    [o] = await mod.run(db_session, [uuid.UUID(a)])
    assert o.result == mod.CONVERTED
    assert (await _get(client, b))["mode"] == "level"
    [again] = await mod.run(db_session, [uuid.UUID(a)])
    assert again.result == mod.ALREADY


async def test_unknown_worksheet_id_exits(db_session):
    mod = _load_script()
    with pytest.raises(SystemExit):
        await mod.run(db_session, [uuid.uuid4()])


# ── 審查修正（2026-12-24）──

async def test_frozen_level_invalid_is_skipped_untouched(client, db_session):
    """凍結版本的 level 有錯：不轉（草稿才轉成 explicit、線為空），也不動它的 level 標註。"""
    mod = _load_script()
    rows = _four_level_rows()
    ws = await _new_ws(client, rows)
    assert (await client.post(f"/api/v2/worksheets/{ws}/level/validate")).status_code == 200
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200
    # 核准後直接改庫弄出離散 level（API 擋不到）
    await db_session.execute(sql("update level_entries set level='1/3' where wi_row_id=:r"), {"r": rows[0]["id"]})
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert (o.result, o.version_status, o.edges) == (mod.SKIPPED, "approved", 0)
    assert (await _get(client, ws))["mode"] == "level"
    lv = (await db_session.execute(sql("select level, ascription from level_entries where wi_row_id=:r"),
                                   {"r": rows[0]["id"]})).one()
    assert lv.level == "1/3" and lv.ascription == "main"  # 沒被清掉


def _no_cub_atomic_rows() -> list[dict]:
    """1 → 2、3（同一個人 wcub7，但都沒有 cub）→ 4。"""
    return [
        _gm(1),
        _gm(2, {"ascription": "main", "level": "2", "worker_cub": "wcub7"}),
        _gm(3, {"ascription": "main", "level": "2", "worker_cub": "wcub7"}),
        _gm(4, {"ascription": "main", "level": "3"}),
    ]


async def test_wcub_without_any_cub_gets_a_new_cub_and_group_column_may_differ(client, db_session):
    mod = _load_script()
    rows = _no_cub_atomic_rows()
    ws = await _new_ws(client, rows)
    before = await _csv(client, ws)
    assert before.status_code == 200, before.text
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert o.result == mod.CONVERTED and o.auto_cubs == [("wcub7", "cub1")], (o.result, o.note, o.auto_cubs)
    assert o.csv_same is True  # 比對放寬為「除 group 欄外相同」
    g = await _get(client, ws)
    assert [(x["key"], x["members"]) for x in g["groups"]] == [("cub1", [rows[1]["id"], rows[2]["id"]])]
    assert [(a["key"], a["group"]) for a in g["atomics"]] == [("wcub7", "cub1")]
    # 除 group 欄外與轉換前相同
    drop = lambda text: [{k: v for k, v in r.items() if k != "group"} for r in _csv_dicts(text)]  # noqa: E731
    assert drop((await _csv(client, ws)).text) == drop(before.text)
    assert (await client.post(f"/api/v2/worksheets/{ws}/publish")).status_code == 200  # 轉完能核准


async def test_new_cub_number_is_smallest_unused(client, db_session):
    mod = _load_script()
    rows = [
        _gm(1, {"ascription": "main", "level": "1", "countersignature": "cub1", "order": 1}),
        _gm(2, {"countersignature": "cub1", "order": 2}),
        _gm(3, {"ascription": "main", "level": "2", "worker_cub": "wcub7"}),
        _gm(4, {"ascription": "main", "level": "2", "worker_cub": "wcub7"}),
    ]
    ws = await _new_ws(client, rows)
    [o] = await mod.run(db_session, [uuid.UUID(ws)])
    assert o.result == mod.CONVERTED and o.auto_cubs == [("wcub7", "cub2")], (o.result, o.note)


async def test_wcub_spread_over_cubs_or_partly_in_cub_needs_review_and_is_untouched(client, db_session):
    mod = _load_script()
    spread = [
        _gm(1, {"ascription": "main", "level": "1", "countersignature": "cub1", "order": 1, "worker_cub": "wcub1"}),
        _gm(2, {"ascription": "main", "level": "2", "countersignature": "cub2", "order": 1, "worker_cub": "wcub1"}),
    ]
    partial = [
        _gm(1, {"ascription": "main", "level": "1", "countersignature": "cub1", "order": 1, "worker_cub": "wcub1"}),
        _gm(2, {"ascription": "main", "level": "2", "worker_cub": "wcub1"}),
    ]
    for rows in (spread, partial):
        ws = await _new_ws(client, rows)
        [o] = await mod.run(db_session, [uuid.UUID(ws)])
        assert o.result == mod.NEEDS_REVIEW and o.edges == 0 and "wcub1" in o.note, (o.result, o.note)
        assert (await _get(client, ws))["mode"] == "level"
        cs = (await db_session.execute(sql("select countersignature, level from level_entries where wi_row_id=:r"),
                                       {"r": rows[0]["id"]})).one()
        assert (cs.countersignature, cs.level) == ("cub1", "1")  # 沒被動


async def test_report_lists_auto_cub_and_needs_review_and_reminds_backup(capsys):
    mod = _load_script()
    wid = uuid.uuid4()
    mod.report([
        mod.Outcome(wid, "draft", 3, mod.CONVERTED, edges=2, csv_same=True, auto_cubs=[("wcub7", "cub1")]),
        mod.Outcome(uuid.uuid4(), "draft", 2, mod.NEEDS_REVIEW, note="wcub1 分散"),
    ], apply=False)
    out = capsys.readouterr().out
    assert "備份" in out and "AUTO_CUB" in out and "wcub7→cub1" in out and "NEEDS_REVIEW" in out
