"""ADR-046（2026-12-29 追記）：新建的工時表一律從 explicit 開始；clone 沿用來源的 mode。"""
from __future__ import annotations

import pytest
from _precedence_builders import WS, _get, _gm, _new_ws

pytestmark = pytest.mark.integration


async def _new_sku_id(client) -> str:
    r = await client.get(f"/api/v2/worksheets/{WS}")
    if r.status_code != 200:
        pytest.skip("demo worksheet 未種")
    skus = (await client.get("/api/v2/products")).json()
    for p in skus:
        for s in (await client.get(f"/api/v2/skus?product_id={p['id']}")).json():
            return s["id"]
    pytest.skip("沒有 SKU")


async def test_new_worksheet_is_explicit_and_rows_without_edges_are_not_level_errors(client):
    sku = await _new_sku_id(client)
    r = await client.post(f"/api/v2/skus/{sku}/worksheets", json={"model_label": "explicit-default"})
    assert r.status_code == 201, r.text
    ws = r.json()["worksheet_id"]
    # 寫入沒有排資料的列：level 驗證會當成錯（R3_ORPHAN），explicit 不該
    rows = [_gm(1, {}), _gm(2, {})]
    put = await client.put(f"/api/v2/worksheets/{ws}", json={"rows": rows})
    assert put.status_code == 200, put.text
    g = await _get(client, ws)
    assert g["mode"] == "explicit" and g["derive_issue"] is None
    assert (await client.get(f"/api/v2/worksheets/{ws}")).json()["precedence_mode"] == "explicit"
    for path in ("export/lb-csv", "export/excel"):
        e = await client.get(f"/api/v2/worksheets/{ws}/{path}")
        assert e.status_code == 200, (path, e.text)


async def test_clone_keeps_source_mode(client):
    ws = await _new_ws(client, [_gm(1), _gm(2)])  # demo clone：level 來源
    assert (await _get(client, ws))["mode"] == "level"
    r = await client.post(f"/api/v2/worksheets/{ws}/clone")
    assert r.status_code in (200, 201), r.text
    assert (await _get(client, r.json()["new_worksheet_id"]))["mode"] == "level"
