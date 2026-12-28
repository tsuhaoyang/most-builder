"""核准只能在同 SKU＋同線別的最新版（守則 §1；BL-ENG-25）：真 DB＋真 app。

同一線別出現較新的版本後，舊版不能核准；別的線別的新版本不影響。
退役不限最新版：核准新版不會自動退役舊的已核准版，舊版要能退役。
"""
from __future__ import annotations

import datetime as dt
import uuid

import pytest

pytestmark = pytest.mark.integration

GM_CYCLE = {"seq": "GM", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 25},
            "p5": {"p_base_code": "p_place_none"}}


async def _seed_ws(db_session):
    from ddm_v2.models.v2.org import Product, Site, Sku
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    site = Site(id=uuid.uuid4(), external_code=f"BL25-{uuid.uuid4().hex[:6]}", name_zh="BL25")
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
    return ws, rs


def _save_row(row_id: str, seq_no: int, rs_code: str) -> dict:
    return {"id": row_id, "seq_no": seq_no, "hand": "RH", "frequency": 1, "narrative": f"bl25-{seq_no}",
            "cycle": {**GM_CYCLE, "rule_set_code": rs_code}, "level": {"ascription": "main", "level": str(seq_no)}}


async def _save(client, ws_id, rows, base_revision):
    return await client.put(f"/api/v2/worksheets/{ws_id}", json={"rows": rows, "base_revision": base_revision})


async def _ready(client, db_session, *, model_label=None):
    """一份有一列、level 驗過的 v1；建立時間設在很久以前，讓之後 API 建的版本一定比較新。"""
    from ddm_v2.models.v2.worksheet import ProcessVersion

    ws, rs = await _seed_ws(db_session)
    pv = await db_session.get(ProcessVersion, ws.process_version_id)
    pv.created_at = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
    ws.model_label = model_label
    await db_session.commit()
    r = await _save(client, ws.id, [_save_row(str(uuid.uuid4()), 1, rs.code)], 1)
    assert r.status_code == 200, r.text
    v = await client.post(f"/api/v2/worksheets/{ws.id}/level/validate")
    assert v.status_code == 200 and v.json()["valid"] is True, v.text
    return ws, pv


async def test_older_draft_cannot_be_approved(client, db_session):
    ws, pv = await _ready(client, db_session)
    newer = await client.post(f"/api/v2/skus/{pv.sku_id}/worksheets", json={})
    assert newer.status_code == 201, newer.text
    r = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert r.status_code == 409, r.text
    d = r.json()["error"]["detail"]
    assert d["code"] == "WORKSHEET_NOT_LATEST"
    assert d["latest_worksheet_id"] == newer.json()["worksheet_id"]
    assert d["latest_version_no"] == newer.json()["version_no"]


async def test_newer_version_of_another_line_does_not_block(client, db_session):
    ws, pv = await _ready(client, db_session, model_label="L1")
    other = await client.post(f"/api/v2/skus/{pv.sku_id}/worksheets", json={"model_label": "L2"})
    assert other.status_code == 201, other.text
    r = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert r.status_code == 200, r.text


async def test_blank_and_null_line_are_the_same_line(client, db_session):
    ws, pv = await _ready(client, db_session)  # model_label NULL
    newer = await client.post(f"/api/v2/skus/{pv.sku_id}/worksheets", json={"model_label": ""})
    assert newer.status_code == 201, newer.text
    r = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "WORKSHEET_NOT_LATEST", r.text


async def test_older_approved_can_still_be_retired(client, db_session):
    ws, _pv = await _ready(client, db_session)
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/publish")).status_code == 200
    clone = await client.post(f"/api/v2/worksheets/{ws.id}/clone")  # 同線別的新草稿
    assert clone.status_code == 200, clone.text
    r = await client.post(f"/api/v2/worksheets/{ws.id}/retire")
    assert r.status_code == 200, r.text


async def test_empty_worksheet_cannot_be_approved_with_plain_code(client, db_session):
    """空工時表：回 WORKSHEET_EMPTY（白話原因），不是 Level 驗證的技術訊息。"""
    ws, _rs = await _seed_ws(db_session)
    r = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["detail"]["code"] == "WORKSHEET_EMPTY"


async def test_empty_worksheet_with_old_failed_run_still_returns_worksheet_empty(client, db_session):
    """空表留著舊的失敗 run：仍先回 WORKSHEET_EMPTY，不是 LEVEL_VALIDATION_FAILED。"""
    from ddm_v2.models.v2.level_validation import LevelValidationRun

    ws, _rs = await _seed_ws(db_session)
    db_session.add(LevelValidationRun(
        id=uuid.uuid4(), worksheet_id=ws.id, worksheet_revision=ws.revision_no,
        level_policy_version_id=ws.level_policy_version_id, input_hash="stale", valid=False,
        issues_json=[{"code": "R1"}], output_contract_version="v1", trigger="save", created_by="IEC141289",
    ))
    await db_session.commit()
    r = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["detail"]["code"] == "WORKSHEET_EMPTY"


async def test_explicit_worksheet_with_rows_and_no_run_is_not_reported_empty(client, db_session):
    """explicit 模式 load_level_rows 恆空；有列的表不可被誤報 WORKSHEET_EMPTY。"""
    from sqlalchemy import delete, update

    from ddm_v2.models.v2.level_validation import LevelValidationRun
    from ddm_v2.models.v2.worksheet import MostWorksheet

    ws, rs = await _seed_ws(db_session)
    r = await _save(client, ws.id, [_save_row(str(uuid.uuid4()), 1, rs.code)], 1)
    assert r.status_code == 200, r.text
    await db_session.execute(delete(LevelValidationRun).where(LevelValidationRun.worksheet_id == ws.id))
    await db_session.execute(
        update(MostWorksheet).where(MostWorksheet.id == ws.id).values(precedence_mode="explicit")
    )
    await db_session.commit()
    r = await client.post(f"/api/v2/worksheets/{ws.id}/publish")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["detail"]["code"] == "LEVEL_VALIDATION_REQUIRED"
