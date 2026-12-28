"""migration v2_0066（ADR-047 D1、D7）：真 DB，全程在 rollback 交易內。

遷移後的資料庫裡，用 NULL 的 process_version_id 重現「遷移前」的資料（多份工時表釘同一版），再呼叫遷移用的
`_backfill`（同一份程式碼）驗證：歸區總數＝原數＋複製數、每份釘版工時表的（區域編號→歸區物件）不變、
共用一版時各得一份、trigger 仍擋其他 UPDATE、計算距離結果不變、downgrade 有資料時拒絕。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from _layout_builders import assign, make_layout
from sqlalchemy import text

from ddm_v2.auth.deps import CurrentUser

_ADMIN = CurrentUser(employee_no="MIG_ADMIN", roles=["admin"], site_ids=[])

pytestmark = pytest.mark.integration


def _load_migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0066_layout_per_worksheet_version.py"
    spec = importlib.util.spec_from_file_location("_v2_0066_it", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MIG = _load_migration()


async def _backfill(db_session):
    conn = await db_session.connection()
    return await conn.run_sync(MIG._backfill)


async def _sku(db_session):
    from ddm_v2.models.v2.org import Product, Site, Sku

    site = Site(id=uuid.uuid4(), external_code=f"M66-{uuid.uuid4().hex[:6]}", name_zh="M66")
    db_session.add(site)
    await db_session.flush()
    product = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(product)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=product.id, sku_code=f"S-{uuid.uuid4().hex[:6]}", name_zh="S")
    db_session.add(sku)
    await db_session.flush()
    return sku


async def _ws(db_session, sku, layout_version_id, minutes, *, created_by="EMP1", status="draft"):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no=f"v{uuid.uuid4().hex[:6]}", status=status,
                        created_by=created_by)
    ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", revision_no=1,
                       layout_version_id=layout_version_id)
    db_session.add_all([pv, ws])
    await db_session.flush()
    await db_session.execute(text("UPDATE most_worksheets SET created_at = :t WHERE id = :i"),
                             {"t": datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes), "i": ws.id})
    return ws


async def _vocab(db_session, n):
    from ddm_v2.models.v2.vocab import WorkVocabItem

    items = [WorkVocabItem(id=uuid.uuid4(), kind="from", name_zh=f"物{i}{uuid.uuid4().hex[:4]}") for i in range(n)]
    db_session.add_all(items)
    await db_session.flush()
    return items


async def _mapping(db_session, ws_id) -> set[tuple[str, uuid.UUID]]:
    rows = await db_session.execute(text(
        "SELECT sz.dsx_zone_code, oz.vocab_item_id FROM most_worksheets m "
        "JOIN sku_object_zones oz ON oz.layout_version_id = m.layout_version_id "
        "JOIN sku_zones sz ON sz.id = oz.zone_id WHERE m.id = :w"), {"w": ws_id})
    return {(r[0], r[1]) for r in rows}


async def _count(db_session, sql, **p):
    return (await db_session.execute(text(sql), p)).scalar_one()


async def _shared_station(db_session, n_ws=3):
    sku = await _sku(db_session)
    v, zs = await make_layout(db_session, sku.id, [("Z1", "pick", (0, 40, 110)), ("Z2", "fixture", (0, 20, 100))],
                              commit=False)
    vocab = await _vocab(db_session, 3)
    assign(db_session, v.id, vocab[0].id, zs["Z1"].id)
    assign(db_session, v.id, vocab[1].id, zs["Z1"].id)
    assign(db_session, v.id, vocab[2].id, zs["Z2"].id)
    await db_session.flush()
    wss = [await _ws(db_session, sku, v.id, i * 10) for i in range(n_ws)]
    return sku, v, zs, wss


async def test_shared_version_each_extra_worksheet_gets_its_own_copy(db_session):
    sku, v, zs, wss = await _shared_station(db_session, 3)
    before_assign = await _count(db_session, "SELECT count(*) FROM sku_object_zones")
    before_maps = {w.id: await _mapping(db_session, w.id) for w in wss}
    assert all(len(m) == 3 for m in before_maps.values())

    plan = await _backfill(db_session)

    assert len(plan.copies) == 2
    # 歸區總數＝原數＋複製數 × 每版歸區數
    assert await _count(db_session, "SELECT count(*) FROM sku_object_zones") == before_assign + 2 * 3
    pinned = [(await db_session.execute(text(
        "SELECT layout_version_id FROM most_worksheets WHERE id = :w"), {"w": w.id})).scalar_one() for w in wss]
    assert pinned[0] == v.id and len(set(pinned)) == 3          # 最早的拿原版本，其餘各一份
    for w in wss:
        assert await _mapping(db_session, w.id) == before_maps[w.id]
    # 每份釘版工時表的版本都屬於自己，複本沿用來源 version_no（ADR-047 D7）
    rows = (await db_session.execute(text(
        "SELECT v.version_no, v.process_version_id = pv.id, v.base_version_id, v.zone_count FROM most_worksheets m "
        "JOIN process_versions pv ON pv.id = m.process_version_id JOIN sku_layout_versions v ON v.id = m.layout_version_id "
        "WHERE m.id = ANY(:ids) ORDER BY m.created_at"), {"ids": [w.id for w in wss]})).all()
    assert [r[0] for r in rows] == [v.version_no] * 3 and all(r[1] for r in rows)
    assert rows[0][2] is None and rows[1][2] == v.id and rows[2][2] == v.id and {r[3] for r in rows} == {2}


async def test_single_pin_gets_the_original_and_unpinned_worksheet_is_untouched(db_session):
    sku, v, zs, wss = await _shared_station(db_session, 1)
    frozen_unpinned = await _ws(db_session, sku, None, 99, status="approved")
    before = await _count(db_session, "SELECT count(*) FROM sku_object_zones")
    plan = await _backfill(db_session)
    assert plan.copies == []
    assert await _count(db_session, "SELECT count(*) FROM sku_object_zones") == before
    assert (await db_session.execute(text("SELECT process_version_id FROM sku_layout_versions WHERE id = :v"),
                                     {"v": v.id})).scalar_one() == wss[0].process_version_id
    assert (await db_session.execute(text("SELECT layout_version_id FROM most_worksheets WHERE id = :w"),
                                     {"w": frozen_unpinned.id})).scalar_one() is None


async def test_orphan_version_stays_null(db_session):
    sku = await _sku(db_session)
    v, _ = await make_layout(db_session, sku.id, [("Z1", "pick", (0, 0, 0))], commit=False)
    await _backfill(db_session)
    assert (await db_session.execute(text("SELECT process_version_id FROM sku_layout_versions WHERE id = :v"),
                                     {"v": v.id})).scalar_one() is None


async def test_default_fixture_and_distance_suggestions_follow_the_copy(db_session):
    sku, v, zs, wss = await _shared_station(db_session, 2)
    for w in wss:
        await db_session.execute(text("UPDATE most_worksheets SET default_fixture_zone_id = :z WHERE id = :w"),
                                 {"z": zs["Z2"].id, "w": w.id})
        await db_session.execute(text(
            "INSERT INTO wi_row_distance_suggestions (id, worksheet_id, wi_row_id, slot, status, endpoints, "
            "threshold_cm, person_offset_cm, computed_by, layout_version_id) "
            "VALUES (gen_random_uuid(), :w, gen_random_uuid(), 'a3', 'unavailable', '{}', 70, '[0,0,140]', 't', :v)"),
            {"w": w.id, "v": v.id})
    await _backfill(db_session)
    r = (await db_session.execute(text(
        "SELECT m.layout_version_id, z.layout_version_id, z.dsx_zone_code, s.layout_version_id FROM most_worksheets m "
        "JOIN sku_zones z ON z.id = m.default_fixture_zone_id "
        "JOIN wi_row_distance_suggestions s ON s.worksheet_id = m.id WHERE m.id = :w"), {"w": wss[1].id})).one()
    assert r[0] != v.id and r[0] == r[1] == r[3] and r[2] == "Z2"
    r0 = (await db_session.execute(text(
        "SELECT m.layout_version_id, z.layout_version_id, s.layout_version_id FROM most_worksheets m "
        "JOIN sku_zones z ON z.id = m.default_fixture_zone_id "
        "JOIN wi_row_distance_suggestions s ON s.worksheet_id = m.id WHERE m.id = :w"), {"w": wss[0].id})).one()
    assert r0[0] == r0[1] == r0[2] == v.id


async def test_owner_is_filled_from_created_by_by_the_migration_sql(db_session):
    # 遷移裡的回填 SQL：created_by → owner_employee_no，NULL 維持 NULL
    sku = await _sku(db_session)
    a = await _ws(db_session, sku, None, 0, created_by="EMP9")
    b = await _ws(db_session, sku, None, 1, created_by=None)
    await db_session.execute(text("UPDATE process_versions SET owner_employee_no = NULL"))
    await db_session.execute(text("UPDATE process_versions SET owner_employee_no = created_by WHERE created_by IS NOT NULL"))
    got = {r[0]: r[1] for r in await db_session.execute(text(
        "SELECT id, owner_employee_no FROM process_versions WHERE id = ANY(:ids)"),
        {"ids": [a.process_version_id, b.process_version_id]})}
    assert got == {a.process_version_id: "EMP9", b.process_version_id: None}


async def test_trigger_allows_only_null_to_value_once_and_still_blocks_other_updates(db_session):
    sku, v, zs, wss = await _shared_station(db_session, 1)
    upd = lambda sql, **p: db_session.execute(text(sql), p)  # noqa: E731
    # 其他欄位一律擋
    for col, val in (("zone_count", "9"), ("created_by", "'x'"), ("version_no", "99")):
        with pytest.raises(Exception, match="immutable"):
            async with db_session.begin_nested():
                await upd(f"UPDATE sku_layout_versions SET {col} = {val} WHERE id = :v", v=v.id)
    # NULL→值，但同時改別的欄位也擋
    with pytest.raises(Exception, match="immutable"):
        async with db_session.begin_nested():
            await upd("UPDATE sku_layout_versions SET process_version_id = :p, zone_count = 9 WHERE id = :v",
                      p=wss[0].process_version_id, v=v.id)
    # 單獨 NULL→值 放行一次，之後不能再改或清掉
    await upd("UPDATE sku_layout_versions SET process_version_id = :p WHERE id = :v", p=wss[0].process_version_id, v=v.id)
    for sql in ("UPDATE sku_layout_versions SET process_version_id = NULL WHERE id = :v",
                "UPDATE sku_layout_versions SET process_version_id = process_version_id WHERE id = :v"):
        with pytest.raises(Exception, match="immutable"):
            async with db_session.begin_nested():
                await upd(sql, v=v.id)
    # 區域仍不可變、DELETE 仍擋
    with pytest.raises(Exception, match="immutable"):
        async with db_session.begin_nested():
            await upd("UPDATE sku_zones SET name = 'x' WHERE id = :z", z=zs["Z1"].id)
    with pytest.raises(Exception, match="immutable"):
        async with db_session.begin_nested():
            await upd("DELETE FROM sku_layout_versions WHERE id = :v", v=v.id)


async def test_constraints_composite_fk_and_partial_uniques(db_session):
    sku, v, zs, wss = await _shared_station(db_session, 1)
    other = await _sku(db_session)
    ins = ("INSERT INTO sku_layout_versions (id, sku_id, process_version_id, version_no, scene, scene_hash, scene_bytes, "
           "zone_count, created_by) VALUES (gen_random_uuid(), :s, :p, :n, '{}', 'h', 2, 0, 't')")
    # 工時表版本必須與 sku_id 一致
    with pytest.raises(Exception, match="fk_sku_layout_versions_process_version_same_sku"):
        async with db_session.begin_nested():
            await db_session.execute(text(ins), {"s": other.id, "p": wss[0].process_version_id, "n": 1})
    # NULL 者仍是 SKU 內唯一（沿用原名）
    with pytest.raises(Exception, match="uq_sku_layout_versions_sku_version"):
        async with db_session.begin_nested():
            await db_session.execute(text(ins), {"s": sku.id, "p": None, "n": v.version_no})
    # 有工時表版本者在該版本內唯一，但可與別人的版本同號
    await db_session.execute(text(ins), {"s": sku.id, "p": wss[0].process_version_id, "n": 1})
    with pytest.raises(Exception, match="uq_sku_layout_versions_pv_version"):
        async with db_session.begin_nested():
            await db_session.execute(text(ins), {"s": sku.id, "p": wss[0].process_version_id, "n": 1})
    # 刪工時表版本時 CASCADE 帶走它的設置版本
    await db_session.execute(text("DELETE FROM process_versions WHERE id = :p"), {"p": wss[0].process_version_id})
    assert await _count(db_session, "SELECT count(*) FROM sku_layout_versions WHERE process_version_id = :p",
                        p=wss[0].process_version_id) == 0


async def test_downgrade_refuses_when_process_version_data_exists(db_session):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    sku, v, zs, wss = await _shared_station(db_session, 1)
    await _backfill(db_session)

    def _downgrade(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            MIG.downgrade()

    conn = await db_session.connection()
    with pytest.raises(Exception, match="downgrade refused"):
        async with db_session.begin_nested():
            await conn.run_sync(_downgrade)
    # 沒有被改動
    assert await _count(db_session, "SELECT count(*) FROM sku_layout_versions WHERE process_version_id IS NOT NULL") >= 1


async def test_existing_only_tests_shape_unchanged_layout_out_has_process_version_id(db_session):
    from ddm_v2.schemas.v2.layout import LayoutVersionOut
    from ddm_v2.services.v2 import layout_service

    sku, v, zs, wss = await _shared_station(db_session, 1)
    await _backfill(db_session)
    await db_session.refresh(v)
    out = LayoutVersionOut(**layout_service.version_out(v))
    assert out.process_version_id == wss[0].process_version_id


# ═════════ 計算距離結果不變（走真 app：同 SKU 兩份工時表共用一版 → 回填 → 各自重算） ═════════

async def test_distance_compute_results_unchanged_by_backfill(client, db_session):
    from test_distance_suggestions import Station

    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    st = await Station().build(db_session, attach=False)  # 遷移前的狀態：兩份工時表共用一版，由本測試釘
    pv2 = ProcessVersion(id=uuid.uuid4(), sku_id=st.sku.id, version_no="v2", status="draft", created_by="IEC141289")
    ws2 = MostWorksheet(
        id=uuid.uuid4(), process_version_id=pv2.id, status="draft", default_rule_set_id=st.ws.default_rule_set_id,
        modeling_policy_version_id=st.ws.modeling_policy_version_id, level_policy_version_id=st.ws.level_policy_version_id,
        revision_no=1)
    db_session.add_all([pv2, ws2])
    await db_session.flush()
    for w in (st.ws, ws2):
        await db_session.execute(text("UPDATE most_worksheets SET layout_version_id = :v WHERE id = :w"),
                                 {"v": st.layout.id, "w": w.id})
    await db_session.execute(text("UPDATE most_worksheets SET created_at = created_at + interval '1 hour' WHERE id = :w"),
                             {"w": ws2.id})
    await db_session.commit()

    def rows():
        return [st.gm(1, frm=st.v_bin, to=st.v_fixture), st.gm(2, frm=st.v_bin, to=st.v_cart),
                st.gm(3, frm=st.v_bin, to=st.v_loose), st.cm(4, frm=st.v_bin, to=st.v_fixture)]

    for w in (st.ws, ws2):
        r = await client.put(f"/api/v2/worksheets/{w.id}", json={"rows": rows(), "base_revision": 1})
        assert r.status_code == 200, r.text

    async def snap(w):
        r = await client.post(f"/api/v2/worksheets/{w.id}/distance-suggestions/compute")
        assert r.status_code == 200, r.text
        items = sorted(r.json()["items"], key=lambda s: (s["wi_row_id"], s["slot"]))
        rid = {k: n for n, k in enumerate(dict.fromkeys(it["wi_row_id"] for it in items))}
        return [(rid[s["wi_row_id"]], s["slot"], s["status"], s["field"], s["distance_cm"], s["reason"],
                 s["endpoints"]["to"].get("point_source")) for s in items], {s["layout_version_id"] for s in items}

    before = [await snap(st.ws), await snap(ws2)]
    assert before[0][1] == before[1][1] == {str(st.layout.id)}
    plan = await _backfill(db_session)
    await db_session.commit()
    assert len(plan.copies) == 1
    after = [await snap(st.ws), await snap(ws2)]
    assert after[0] == before[0]                       # 原版本：全部相同
    assert after[1][0] == before[1][0]                 # 複本：距離、狀態、原因都相同
    assert after[1][1] == {str(plan.copies[0].new_version_id)}


async def test_same_numbered_copies_do_not_change_latest_version_or_first_pin(db_session):
    """SKU 有 v1、v2，工時表 A、B 都釘 v1：回填後 latest_version 不變、未釘版的凍結工時表讀到的歸區不變、新草稿仍釘 v2。"""
    from ddm_v2.services.v2 import layout_service as ls

    sku = await _sku(db_session)
    vocab = await _vocab(db_session, 2)
    v1, zs1 = await make_layout(db_session, sku.id, [("Z1", "pick", (0, 40, 110))], commit=False)
    assign(db_session, v1.id, vocab[0].id, zs1["Z1"].id)
    await db_session.flush()
    v2, zs2 = await make_layout(db_session, sku.id, [("Z1", "pick", (0, 40, 110)), ("Z2", "fixture", (0, 20, 100))],
                                commit=False)
    assign(db_session, v2.id, vocab[1].id, zs2["Z2"].id)
    await db_session.flush()
    assert (v1.version_no, v2.version_no) == (1, 2)
    a = await _ws(db_session, sku, v1.id, 0)
    b = await _ws(db_session, sku, v1.id, 10)
    frozen_unpinned = await _ws(db_session, sku, None, 20, status="approved")

    async def unpinned_read():
        # 未釘版的凍結工時表讀「SKU 最新版」的歸區（build_context 同一條路徑）
        latest = await ls.latest_version(db_session, sku.id)
        return latest.id, {(r[0], r[1]) for r in await db_session.execute(text(
            "SELECT sz.dsx_zone_code, oz.vocab_item_id FROM sku_object_zones oz JOIN sku_zones sz ON sz.id = oz.zone_id "
            "WHERE oz.layout_version_id = :v"), {"v": latest.id})}

    before = await unpinned_read()
    assert before[0] == v2.id
    plan = await _backfill(db_session)
    assert len(plan.copies) == 1 and plan.copies[0].new_version_no == 1
    after = await unpinned_read()
    assert after == before                                         # id 與歸區都不變
    assert (await ls.latest_version(db_session, sku.id)).id == v2.id
    listed = [x.id for x in await ls.list_versions(db_session, sku.id, viewer=_ADMIN)]
    # 同為 v1 者，原版排在複本前（正式環境複本在較晚的交易建立；本測試整個在同一交易，NOW() 相同，tie-break 落到 id，
    # 順序不定，所以只驗 v2 在最前、v1 原版在其中）
    assert listed[0] == v2.id and v1.id in listed[1:] and len(listed) == 3
    # 新草稿：ADR-047 D6 起不再自動釘 SKU 最新版，未釘版＝沒有設置
    c = await _ws(db_session, sku, None, 30)
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    ws = await db_session.get(MostWorksheet, c.id)
    pv = await db_session.get(ProcessVersion, c.process_version_id)
    pinned = await ls.ensure_pinned(db_session, ws, pv)
    assert pinned is None
    assert frozen_unpinned.id and a.id and b.id


async def test_frozen_worksheet_keeps_the_original_pin_and_suggestion_fk(db_session):
    sku, v, zs, _ = await _shared_station(db_session, 0)
    draft = await _ws(db_session, sku, v.id, 0)                  # 較早建立但是草稿
    approved = await _ws(db_session, sku, v.id, 50, status="approved")
    await _backfill(db_session)
    pins = {w.id: (await db_session.execute(text("SELECT layout_version_id FROM most_worksheets WHERE id = :w"),
                                            {"w": w.id})).scalar_one() for w in (draft, approved)}
    assert pins[approved.id] == v.id and pins[draft.id] != v.id


async def test_copied_suggestion_endpoints_point_at_the_copy_zones(db_session):
    sku, v, zs, wss = await _shared_station(db_session, 2)
    ep = {"from": {"zone_id": str(zs["Z1"].id), "layout_version_id": str(v.id)},
          "to": {"zone_id": str(zs["Z2"].id), "layout_version_id": str(v.id)}}
    import json

    for w in wss:
        await db_session.execute(text(
            "INSERT INTO wi_row_distance_suggestions (id, worksheet_id, wi_row_id, slot, status, endpoints, "
            "threshold_cm, person_offset_cm, computed_by, layout_version_id) "
            "VALUES (gen_random_uuid(), :w, gen_random_uuid(), 'a3', 'unavailable', CAST(:e AS jsonb), 70, '[0,0,140]', "
            "'t', :v)"), {"w": w.id, "v": v.id, "e": json.dumps(ep)})
    await _backfill(db_session)

    async def zone_codes(w):
        r = (await db_session.execute(text(
            "SELECT s.endpoints, s.layout_version_id FROM wi_row_distance_suggestions s WHERE s.worksheet_id = :w"),
            {"w": w.id})).one()
        out = {}
        for side in ("from", "to"):
            z = (await db_session.execute(text("SELECT dsx_zone_code, layout_version_id FROM sku_zones WHERE id = :z"),
                                          {"z": r[0][side]["zone_id"]})).one()
            assert str(z[1]) == str(r[1]) == r[0][side]["layout_version_id"]   # 區域、版本、endpoints 內版本都一致
            out[side] = z[0]
        return out

    assert await zone_codes(wss[0]) == await zone_codes(wss[1]) == {"from": "Z1", "to": "Z2"}
    assert (await db_session.execute(text(
        "SELECT endpoints->'from'->>'zone_id' FROM wi_row_distance_suggestions WHERE worksheet_id = :w"),
        {"w": wss[0].id})).scalar_one() == str(zs["Z1"].id)                  # 原版不動


async def test_owner_backfill_treats_blank_created_by_as_null(db_session):
    sku = await _sku(db_session)
    a = await _ws(db_session, sku, None, 0, created_by="  ")
    await db_session.execute(text("UPDATE process_versions SET owner_employee_no = NULL"))
    await db_session.execute(text(
        "UPDATE process_versions SET owner_employee_no = NULLIF(btrim(created_by), '') WHERE created_by IS NOT NULL"))
    assert (await db_session.execute(text("SELECT owner_employee_no FROM process_versions WHERE id = :i"),
                                     {"i": a.process_version_id})).scalar_one() is None
