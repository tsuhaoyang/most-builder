"""區域類型、物件歸區、這份 WI 用到的物件（ADR-038 D5；ADR-041 §3.5 修訂）：真 DB＋真 app。

區域在 DSX 的設置版本裡（版本、session、擷取見 test_layouts.py）；這裡直接在 DB 建版本，測歸區：
- 類型：固定五種，不能新增；DB 也擋別的代碼。區域沒有手動新增／修改／刪除端點。
- 歸區按工時表釘住的設置版本記：取消歸區、不能歸進別的版本（或別的 SKU）的區域、物件不存在 404、SKU 還沒有設置 409。
- 這份 WI 用到的物件：去重、列出角色與列數、附目前歸區。
- 權限：讀 viewer、寫 analyst。
- migration v2_0060 的約束與 downgrade 拒絕條件用的計數；版本與區域不可變（trigger）。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid

import pytest
from _layout_builders import assign, make_layout
from sqlalchemy import text

pytestmark = pytest.mark.integration


def _load_migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0060_sku_layout_versions.py"
    spec = importlib.util.spec_from_file_location("_v2_0060", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MIG = _load_migration()


async def _sku(db_session):
    from ddm_v2.models.v2.org import Product, Site, Sku

    site = Site(id=uuid.uuid4(), external_code=f"W7-{uuid.uuid4().hex[:6]}", name_zh="W7")
    db_session.add(site)
    await db_session.flush()
    product = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(product)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=product.id, sku_code=f"S-{uuid.uuid4().hex[:6]}", name_zh="S")
    db_session.add(sku)
    await db_session.commit()
    return sku


async def _vocab(db_session, kind="from", name=None):
    from ddm_v2.models.v2.vocab import WorkVocabItem

    v = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=name or f"物件{uuid.uuid4().hex[:4]}")
    db_session.add(v)
    await db_session.commit()
    return v


async def _user(client, role: str | None) -> dict:
    emp = f"UT_W7_{(role or 'viewer').upper()}_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users",
                          json={"employee_no": emp, "display_name": emp, "roles": [role] if role else []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


def _code(r) -> str:
    return r.json()["error"]["code"]


async def _ws(db_session, sku):
    """一份草稿工時表（掛在這個 SKU 底下）。"""
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no=f"v{uuid.uuid4().hex[:6]}", status="draft", created_by="IEC141289")
    ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", revision_no=1)
    db_session.add_all([pv, ws])
    await db_session.flush()
    await db_session.commit()
    return ws


# ═════════ 類別 ═════════

async def test_categories_are_the_fixed_five_and_manual_endpoints_are_gone(client, db_session):
    r = await client.get("/api/v2/zone-categories")
    assert [c["code"] for c in r.json()] == ["pick", "assembly", "tool", "trash", "fixture"]
    assert all(c["builtin"] for c in r.json())
    sku = await _sku(db_session)
    body = {"code": "c_x", "name_zh": "測試區", "name_en": "Test"}
    assert (await client.post("/api/v2/zone-categories", json=body)).status_code == 405
    assert (await client.post(f"/api/v2/skus/{sku.id}/zones", json={"name": "x"})).status_code in (404, 405)
    assert (await client.post(f"/api/v2/skus/{sku.id}/zones/sync")).status_code in (404, 405)
    assert (await client.get(f"/api/v2/skus/{sku.id}/object-zones")).status_code in (404, 405)
    assert (await client.get("/api/v2/dsx/objects")).status_code == 404


# ═════════ 物件歸區 ═════════

async def test_object_zone_assignment_is_per_pinned_version(client, db_session):
    sku, other = await _sku(db_session), await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1, zs = await make_layout(db_session, sku.id, [("Z1", "pick", (1, 2, 3)), ("Z2", "assembly", (4, 5, 6))],
                               worksheet_id=ws.id)
    _v_other, zs_other = await make_layout(db_session, other.id, [("Z1", "pick", (1, 2, 3))])
    vo1, vo2 = await _vocab(db_session), await _vocab(db_session, kind="to")
    url = f"/api/v2/worksheets/{ws.id}/object-zones"
    z1, z2, foreign = str(zs["Z1"].id), str(zs["Z2"].id), str(zs_other["Z1"].id)

    r = await client.put(url, json={"items": [{"vocab_item_id": str(vo1.id), "zone_id": z1},
                                              {"vocab_item_id": str(vo2.id), "zone_id": z1},
                                              {"vocab_item_id": str(vo2.id), "zone_id": z2}]})
    assert r.status_code == 200, r.text
    assert r.json()["layout_version_id"] == str(v1.id), "歸在這份工時表釘住的版本"
    got = {i["vocab_item_id"]: i["zone_id"] for i in r.json()["items"]}
    assert got == {str(vo1.id): z1, str(vo2.id): z2}, "同一請求同一物件以最後一筆為準"

    r = await client.put(url, json={"items": [{"vocab_item_id": str(vo1.id), "zone_id": foreign}]})
    assert r.status_code == 422 and _code(r) == "ZONE_NOT_IN_LAYOUT", "別的 SKU 的區域不能歸"
    assert r.json()["error"]["detail"]["zone_ids"] == [foreign]
    r = await client.put(url, json={"items": [{"vocab_item_id": str(uuid.uuid4()), "zone_id": z1}]})
    assert r.status_code == 404 and r.json()["error"]["detail"]["resource"] == "vocab_item"
    retired = await _vocab(db_session)
    retired.is_active = False
    await db_session.commit()
    r = await client.put(url, json={"items": [{"vocab_item_id": str(retired.id), "zone_id": z1}]})
    assert r.status_code == 404, "停用的物件不能再歸區"

    r = await client.put(url, json={"items": [{"vocab_item_id": str(vo1.id), "zone_id": None}]})
    assert [i["vocab_item_id"] for i in r.json()["items"]] == [str(vo2.id)]
    # 歸區按版本記：另一個 SKU 的工時表看不到（它沒釘版＝沒有設置，不回退 SKU 最新版）
    ws_other = await _ws(db_session, other)
    got = (await client.get(f"/api/v2/worksheets/{ws_other.id}/object-zones")).json()
    assert got["items"] == [] and got["layout_version_id"] is None
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/object-zones")).status_code == 404


async def test_no_layout_yet_cannot_assign_but_can_read(client, db_session):
    sku = await _sku(db_session)
    ws = await _ws(db_session, sku)
    r = await client.get(f"/api/v2/worksheets/{ws.id}/object-zones")
    assert r.status_code == 200 and r.json() == {"sku_id": str(sku.id), "layout_version_id": None, "items": []}
    v = await _vocab(db_session)
    r = await client.put(f"/api/v2/worksheets/{ws.id}/object-zones",
                         json={"items": [{"vocab_item_id": str(v.id), "zone_id": str(uuid.uuid4())}]})
    assert r.status_code == 409 and _code(r) == "NO_LAYOUT", r.text


async def test_worksheet_objects_are_deduplicated_with_assignment(client, db_session):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow

    sku = await _sku(db_session)
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no=f"v{uuid.uuid4().hex[:6]}", status="draft", created_by="IEC141289")
    ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", revision_no=1)
    db_session.add_all([pv, ws])
    await db_session.flush()
    bin_, fixture, part = (await _vocab(db_session, "from", "白料盒"), await _vocab(db_session, "to", "治具"),
                           await _vocab(db_session, "object", "零件"))
    db_session.add_all([
        WiRow(id=uuid.uuid4(), worksheet_id=ws.id, seq_no=1, frequency=1, from_vocab_id=bin_.id,
              to_vocab_id=fixture.id, object_vocab_id=part.id),
        WiRow(id=uuid.uuid4(), worksheet_id=ws.id, seq_no=2, frequency=1, from_vocab_id=fixture.id),
        WiRow(id=uuid.uuid4(), worksheet_id=ws.id, seq_no=3, frequency=1),
    ])
    await db_session.commit()
    v, zs = await make_layout(db_session, sku.id, [("Z-FIX", "fixture", (0, 35, 95))], worksheet_id=ws.id)
    z = str(zs["Z-FIX"].id)
    await client.put(f"/api/v2/worksheets/{ws.id}/object-zones",
                     json={"items": [{"vocab_item_id": str(fixture.id), "zone_id": z}]})
    r = await client.get(f"/api/v2/worksheets/{ws.id}/objects")
    assert r.status_code == 200, r.text
    assert r.json()["layout_version_id"] == str(v.id)
    objs = {o["name_zh"]: o for o in r.json()["objects"]}
    assert set(objs) == {"白料盒", "治具", "零件"}
    assert objs["治具"]["roles"] == ["from", "to"] and objs["治具"]["row_count"] == 2
    assert objs["治具"]["zone_id"] == z and objs["白料盒"]["zone_id"] is None
    assert r.json()["objects"][-1]["name_zh"] == "治具", "還沒歸區的排前面"
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/objects")).status_code == 404


# ═════════ 權限 ═════════

async def test_roles(client, db_session):
    sku = await _sku(db_session)
    ws = await _ws(db_session, sku)
    await make_layout(db_session, sku.id, [("Z1", "pick", (1, 2, 3))])
    viewer = await _user(client, None)
    # viewer 看不到別人的草稿（Q2 改判 2026-12-29）：讀寫都是 404，守門先於角色門檻
    assert (await client.get(f"/api/v2/worksheets/{ws.id}/object-zones", headers=viewer)).status_code == 404
    assert (await client.get(f"/api/v2/worksheets/{ws.id}/objects", headers=viewer)).status_code == 404
    r = await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", headers=viewer,
                         json={"items": [{"vocab_item_id": str(uuid.uuid4()), "zone_id": None}]})
    assert r.status_code == 404


# ═════════ migration、不可變 ═════════

async def test_constraints_immutability_and_downgrade_count(client, db_session):
    sku = await _sku(db_session)
    sku_id = sku.id
    v, zs = await make_layout(db_session, sku_id, [("Z1", "pick", (1, 2, 3))])
    vid, zid = v.id, zs["Z1"].id
    with pytest.raises(Exception, match="ck_zone_categories_fixed_codes"):
        await db_session.execute(text(
            "INSERT INTO zone_categories (id, code, name_zh, name_en, created_by) "
            "VALUES (gen_random_uuid(), 'shelf', 'x', 'x', 't')"))
    await db_session.rollback()
    # 同一版本裡區域編號唯一、版本號每個 SKU 唯一
    with pytest.raises(Exception, match="uq_sku_zones_version_code"):
        await db_session.execute(text(
            "INSERT INTO sku_zones (id, layout_version_id, category_id, name, dsx_zone_code, center_x, center_y, center_z) "
            "SELECT gen_random_uuid(), layout_version_id, category_id, 'dup', dsx_zone_code, 0, 0, 0 FROM sku_zones "
            "WHERE id = :i"), {"i": zid})
    await db_session.rollback()
    with pytest.raises(Exception, match="uq_sku_layout_versions_sku_version"):
        await db_session.execute(text(
            "INSERT INTO sku_layout_versions (id, sku_id, version_no, scene, scene_hash, scene_bytes, zone_count, "
            "created_by) VALUES (gen_random_uuid(), :s, 1, '{}', 'h', 2, 0, 't')"), {"s": sku_id})
    await db_session.rollback()
    # 歸區的區域必須是同一個版本的
    _other_v, other_zs = await make_layout(db_session, sku_id, [("Z9", "pick", (1, 1, 1))])
    other_zone_id = other_zs["Z9"].id
    vocab = await _vocab(db_session)
    vocab_id = vocab.id
    with pytest.raises(Exception, match="fk_sku_object_zones_zone_same_version"):
        await db_session.execute(text(
            "INSERT INTO sku_object_zones (layout_version_id, vocab_item_id, zone_id, assigned_by) "
            "VALUES (:v, :o, :z, 't')"), {"v": vid, "o": vocab_id, "z": other_zone_id})
    await db_session.rollback()
    # 不可變：版本與區域不能 UPDATE、不能直接 DELETE
    for sql in ("UPDATE sku_layout_versions SET created_by = 'x' WHERE id = :v", "DELETE FROM sku_layout_versions WHERE id = :v",
                "UPDATE sku_zones SET name = 'x' WHERE id = :z", "DELETE FROM sku_zones WHERE id = :z"):
        with pytest.raises(Exception, match="immutable"):
            await db_session.execute(text(sql), {"v": vid, "z": zid})
        await db_session.rollback()
    # 不能對「先前交易建立」的版本再塞新區域。測試整個跑在同一個交易裡（now() 不變），所以用過去的 created_at 模擬
    old_vid = uuid.uuid4()
    await db_session.execute(text(
        "INSERT INTO sku_layout_versions (id, sku_id, version_no, scene, scene_hash, scene_bytes, zone_count, "
        "created_by, created_at) VALUES (:v, :s, 99, '{}', 'h', 2, 0, 't', now() - interval '1 hour')"),
        {"v": old_vid, "s": sku_id})
    with pytest.raises(Exception, match="immutable"):
        await db_session.execute(text(
            "INSERT INTO sku_zones (id, layout_version_id, category_id, name, dsx_zone_code, center_x, center_y, center_z) "
            "SELECT gen_random_uuid(), :v, category_id, 'late', 'Z-LATE', 0, 0, 0 FROM sku_zones WHERE id = :i"),
            {"v": old_vid, "i": zid})
    await db_session.rollback()
    for t in ("sku_layout_versions", "sku_zones"):
        with pytest.raises(Exception, match="immutable"):
            await db_session.execute(text(f"TRUNCATE {t} CASCADE"))
        await db_session.rollback()
    assert (await db_session.execute(text(MIG.SQL_COUNT_BLOCKERS))).scalar_one() >= 2
    # SKU 刪除時版本、區域、歸區一起 CASCADE（不會被不可變 trigger 擋住）
    assign(db_session, vid, vocab_id, zid)
    await db_session.commit()
    await db_session.execute(text("DELETE FROM skus WHERE id = :s"), {"s": sku_id})
    await db_session.commit()
    n = (await db_session.execute(text(
        "SELECT (SELECT count(*) FROM sku_layout_versions WHERE sku_id = :s) "
        "+ (SELECT count(*) FROM sku_zones WHERE id = :z) + (SELECT count(*) FROM sku_object_zones WHERE zone_id = :z)"),
        {"s": sku_id, "z": zid})).scalar_one()
    assert n == 0
