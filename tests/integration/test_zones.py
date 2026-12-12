"""區域、DSX 同步、物件歸區（ADR-038 D5，W7a；ADR-041 §3.5）：真 DB＋真 app；DSX 是測試內的假 ASGI app。

鎖住的事：
- 類別：固定五種（pick／assembly／tool／trash／fixture），不能新增；DB 也擋別的代碼。
- 區域只由同步建立：手動新增、修改、刪除區域與 DSX 物件清單端點都已移除。
- 同步：拉 DSX placements（含區域與作業員）、存快照；依 DSX 編號新增或更新區域（名稱、類型、中心）；
  DSX 已無的區域沒有物件就刪、有物件就留著標 dsx_missing 並清掉中心；DSX 又回來時恢復。
  DSX 未開 503 DSX_DISABLED、連不到或格式不符 502 DSX_UNREACHABLE、未就緒 409 DSX_NOT_READY；失敗時什麼都不寫。
  同步後 DSX 座標再變，已存的中心不變（要再按同步）。
- 物件歸區：按 SKU 記住、取消歸區、不能指到別的 SKU 的區域、物件不存在 404。
- 這份 WI 用到的物件：去重、列出角色與列數、附目前歸區。
- 權限：讀 viewer、寫 analyst。
- migration v2_0059 的約束與 downgrade 拒絕條件用的計數。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import select, text

from ddm_v2.services.v2 import dsx_client
from ddm_v2.settings import get_settings

pytestmark = pytest.mark.integration


def _load_migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0059_dsx_zones.py"
    spec = importlib.util.spec_from_file_location("_v2_0059", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MIG = _load_migration()


class FakeDsx:
    """可設定回應的假 DSX data-service。"""

    def __init__(self) -> None:
        self.ready = True
        self.status = 200
        # code → (name, type, (x, y, z))
        self.zones: dict[str, tuple[str, str, tuple]] = {
            "Z-PICK": ("白料盒區", "pick", (40.0, 10.0, 90.0)),
            "Z-FIX": ("治具區", "fixture", (0.0, 35.0, 95.0)),
        }
        self.operator: tuple[float, float, float] | None = (0.0, 0.0, 95.0)
        self.placements: dict[str, tuple[float, float, float]] = {
            "operator": (0.0, 0.0, 0.0), "bin_white": (40.0, 10.0, 90.0), "fixture": (0.0, 35.0, 95.0),
        }
        self.revision = 3
        self.calls: list[str] = []
        self.app = FastAPI()

        @self.app.get("/api/v1/placements")
        def placements():
            self.calls.append("placements")
            if self.status != 200:
                return JSONResponse({"detail": "boom"}, status_code=self.status)
            return {
                "station_id": "st-1", "placement_revision": self.revision, "ready": self.ready,
                "placements": [
                    {"object_id": k, "station_local_cm": {"x": 0, "y": 0, "z": 0},
                     "anchor_cm": {"x": x, "y": y, "z": z}}
                    for k, (x, y, z) in self.placements.items()
                ],
                "zones": [{"code": c, "name": n, "type": t, "center_cm": dict(zip("xyz", pt, strict=True))}
                          for c, (n, t, pt) in self.zones.items()],
                **({"operator": {"code": "OP-1", "body_center_cm": dict(zip("xyz", self.operator, strict=True))}}
                   if self.operator else {}),
            }


@pytest.fixture
def dsx(monkeypatch):
    fake = FakeDsx()
    monkeypatch.setattr(
        dsx_client, "_make_client",
        lambda timeout_s: httpx.AsyncClient(transport=httpx.ASGITransport(app=fake.app), timeout=timeout_s),
    )
    monkeypatch.setenv("DDM_DSX_INTEGRATION_ENABLED", "1")
    monkeypatch.setenv("DDM_DSX_API_BASE_URL", "http://dsx.test")
    get_settings.cache_clear()
    yield fake
    get_settings.cache_clear()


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


async def _zone(db_session, sku_id, code, *, type_="pick", name=None, center=(1.0, 2.0, 3.0)) -> dict:
    """直接建一個區域（物件歸區相關測試用；正式路徑只有同步會建區域）。"""
    from ddm_v2.models.v2.zone import SkuZone, ZoneCategory

    cat = (await db_session.execute(select(ZoneCategory).where(ZoneCategory.code == type_))).scalar_one()
    x, y, z = (Decimal(str(v)) for v in center) if center else (None, None, None)
    zone = SkuZone(id=uuid.uuid4(), sku_id=sku_id, category_id=cat.id, name=name or code, dsx_zone_code=code,
                   center_x=x, center_y=y, center_z=z, created_by="t")
    db_session.add(zone)
    await db_session.commit()
    return {"id": str(zone.id)}


def _code(r) -> str:
    return r.json()["error"]["code"]


# ═════════ 類別 ═════════

async def test_categories_are_the_fixed_five_and_manual_endpoints_are_gone(client, db_session):
    r = await client.get("/api/v2/zone-categories")
    assert [c["code"] for c in r.json()] == ["pick", "assembly", "tool", "trash", "fixture"]
    assert all(c["builtin"] for c in r.json())
    sku = await _sku(db_session)
    z = await _zone(db_session, sku.id, "Z1")
    body = {"code": "c_x", "name_zh": "測試區", "name_en": "Test"}
    assert (await client.post("/api/v2/zone-categories", json=body)).status_code == 405
    assert (await client.post(f"/api/v2/skus/{sku.id}/zones", json={"name": "x"})).status_code == 405
    for method in ("patch", "delete"):
        assert (await getattr(client, method)(f"/api/v2/zones/{z['id']}")).status_code in (404, 405)
    assert (await client.get("/api/v2/dsx/objects")).status_code == 404


# ═════════ 同步 ═════════

async def test_sync_creates_updates_and_retires_zones(client, db_session, dsx):
    sku = await _sku(db_session)
    r = await client.post(f"/api/v2/skus/{sku.id}/zones/sync")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["snapshot"]["placement_revision"] == 3 and body["snapshot"]["placement_count"] == 3
    assert body["snapshot"]["operator"] == {"code": "OP-1", "x": 0.0, "y": 0.0, "z": 95.0}
    zones = {z["dsx_zone_code"]: z for z in body["zones"]}
    assert set(zones) == {"Z-PICK", "Z-FIX"} and len(body["added_zone_ids"]) == 2
    assert body["missing_zone_ids"] == [] and body["removed_count"] == 0 and body["previous_snapshot"] is None
    cats = {c["id"]: c["code"] for c in (await client.get("/api/v2/zone-categories")).json()}
    pick = zones["Z-PICK"]
    assert (pick["name"], cats[pick["category_id"]], pick["dsx_missing"]) == ("白料盒區", "pick", False)
    assert pick["center"] == {"x": 40.0, "y": 10.0, "z": 90.0} and pick["center_snapshot_id"] == body["snapshot"]["id"]

    # DSX 裡被拖動，沒按同步 → 已存的中心不變（I6）
    dsx.zones["Z-PICK"] = ("白料盒區", "pick", (99.0, 99.0, 99.0))
    listed = (await client.get(f"/api/v2/skus/{sku.id}/zones")).json()
    assert next(z for z in listed["zones"] if z["id"] == pick["id"])["center"]["x"] == 40.0
    assert listed["last_snapshot"]["id"] == body["snapshot"]["id"] and listed["last_snapshot"]["operator"]["z"] == 95.0

    # 第二次同步：同一個 DSX 編號更新原區域（id 不變）；改名、改類型跟著 DSX
    v = await _vocab(db_session)
    await client.put(f"/api/v2/skus/{sku.id}/object-zones",
                     json={"items": [{"vocab_item_id": str(v.id), "zone_id": zones["Z-FIX"]["id"]}]})
    dsx.zones["Z-PICK"] = ("料盒（右）", "assembly", (41.0, 10.0, 90.0))
    dsx.revision = 4
    again = (await client.post(f"/api/v2/skus/{sku.id}/zones/sync")).json()
    z2 = {z["dsx_zone_code"]: z for z in again["zones"]}
    assert again["previous_snapshot"]["id"] == body["snapshot"]["id"] and again["added_zone_ids"] == []
    assert z2["Z-PICK"]["id"] == pick["id"] and z2["Z-PICK"]["name"] == "料盒（右）"
    assert cats[z2["Z-PICK"]["category_id"]] == "assembly" and z2["Z-PICK"]["center"]["x"] == 41.0

    # DSX 少了區域：沒有物件的刪掉；有物件的留著、標 DSX 已無、中心清空
    del dsx.zones["Z-PICK"], dsx.zones["Z-FIX"]
    dsx.operator = None
    gone = (await client.post(f"/api/v2/skus/{sku.id}/zones/sync")).json()
    assert gone["removed_count"] == 1 and gone["missing_zone_ids"] == [zones["Z-FIX"]["id"]]
    assert [(z["dsx_zone_code"], z["dsx_missing"], z["center"]) for z in gone["zones"]] == [("Z-FIX", True, None)]
    assert gone["snapshot"]["operator"] is None
    # 不能再把別的物件歸進 DSX 已無的區域；已經在那裡的重送現值放行
    url = f"/api/v2/skus/{sku.id}/object-zones"
    v2 = await _vocab(db_session)
    r = await client.put(url, json={"items": [{"vocab_item_id": str(v2.id), "zone_id": zones["Z-FIX"]["id"]}]})
    assert r.status_code == 422 and _code(r) == "ZONE_NOT_IN_DSX", r.text
    assert r.json()["error"]["detail"]["vocab_item_ids"] == [str(v2.id)]
    r = await client.put(url, json={"items": [{"vocab_item_id": str(v.id), "zone_id": zones["Z-FIX"]["id"]}]})
    assert r.status_code == 200, r.text
    # DSX 又回來：恢復
    dsx.zones["Z-FIX"] = ("治具區", "fixture", (0.0, 35.0, 95.0))
    back = (await client.post(f"/api/v2/skus/{sku.id}/zones/sync")).json()
    assert [(z["id"], z["dsx_missing"]) for z in back["zones"]] == [(zones["Z-FIX"]["id"], False)]

    from ddm_v2.models.v2.zone import SkuPlacementSnapshot

    stored = await db_session.get(SkuPlacementSnapshot, uuid.UUID(body["snapshot"]["id"]))
    assert {p["point_source"] for p in stored.placements} == {"anchor"}
    assert {z["code"] for z in stored.zones} == {"Z-PICK", "Z-FIX"}


@pytest.mark.parametrize(("setup", "status", "code"), [
    ("not_ready", 409, "DSX_NOT_READY"),
    ("http_409", 409, "DSX_NOT_READY"),
    ("http_500", 502, "DSX_UNREACHABLE"),
    ("bad_coord", 502, "DSX_UNREACHABLE"),
    ("bad_zone_type", 502, "DSX_UNREACHABLE"),
])
async def test_sync_failures_are_distinct_and_write_nothing(client, db_session, dsx, setup, status, code):
    sku = await _sku(db_session)
    await _zone(db_session, sku.id, "Z-PICK")
    if setup == "not_ready":
        dsx.ready = False
    elif setup == "http_409":
        dsx.status = 409
    elif setup == "http_500":
        dsx.status = 500
    elif setup == "bad_zone_type":
        dsx.zones["Z-X"] = ("貨架", "shelf", (0.0, 0.0, 0.0))
    else:
        dsx.placements["bin_white"] = ("not-a-number", 0.0, 0.0)  # type: ignore[assignment]
    r = await client.post(f"/api/v2/skus/{sku.id}/zones/sync")
    assert r.status_code == status and _code(r) == code, r.text
    listed = (await client.get(f"/api/v2/skus/{sku.id}/zones")).json()
    assert listed["last_snapshot"] is None
    assert [(z["dsx_zone_code"], z["center"]) for z in listed["zones"]] == [("Z-PICK", {"x": 1.0, "y": 2.0, "z": 3.0})]


async def test_sync_refuses_more_zones_than_the_cap(client, db_session, dsx, monkeypatch):
    """上限算同步後的總數：DSX 這次的區域＋DSX 已無但還有物件而留著的。超過就整份拒絕、什麼都不寫。"""
    from ddm_v2.services.v2 import zone_service

    sku = await _sku(db_session)
    kept = await _zone(db_session, sku.id, "Z-OLD")
    v = await _vocab(db_session)
    await client.put(f"/api/v2/skus/{sku.id}/object-zones",
                     json={"items": [{"vocab_item_id": str(v.id), "zone_id": kept["id"]}]})
    monkeypatch.setattr(zone_service, "MAX_ZONES_PER_SKU", 2)  # DSX 回 2 個＋留著的 1 個 = 3
    r = await client.post(f"/api/v2/skus/{sku.id}/zones/sync")
    assert r.status_code == 422 and _code(r) == "VALIDATION_ERROR", r.text
    listed = (await client.get(f"/api/v2/skus/{sku.id}/zones")).json()
    assert [z["dsx_zone_code"] for z in listed["zones"]] == ["Z-OLD"] and listed["last_snapshot"] is None


async def test_old_snapshots_are_pruned(client, db_session, dsx, monkeypatch):
    from sqlalchemy import func, select

    from ddm_v2.models.v2.zone import SkuPlacementSnapshot
    from ddm_v2.services.v2 import zone_service

    monkeypatch.setattr(zone_service, "KEEP_SNAPSHOTS_PER_SKU", 2)
    sku = await _sku(db_session)
    ids = [(await client.post(f"/api/v2/skus/{sku.id}/zones/sync")).json()["snapshot"]["id"] for _ in range(3)]
    n = (await db_session.execute(select(func.count()).select_from(SkuPlacementSnapshot)
                                  .where(SkuPlacementSnapshot.sku_id == sku.id))).scalar_one()
    assert n == 2
    listed = (await client.get(f"/api/v2/skus/{sku.id}/zones")).json()
    assert listed["last_snapshot"]["id"] == ids[-1]
    assert {x["center_snapshot_id"] for x in listed["zones"]} == {ids[-1]}


async def test_sync_when_dsx_is_off(client, db_session, monkeypatch):
    monkeypatch.setenv("DDM_DSX_INTEGRATION_ENABLED", "0")
    get_settings.cache_clear()
    try:
        sku = await _sku(db_session)
        r = await client.post(f"/api/v2/skus/{sku.id}/zones/sync")
        assert r.status_code == 503 and _code(r) == "DSX_DISABLED", r.text
    finally:
        get_settings.cache_clear()


# ═════════ 物件歸區 ═════════

async def test_object_zone_assignment(client, db_session):
    sku = await _sku(db_session)
    other = await _sku(db_session)
    z1 = await _zone(db_session, sku.id, "Z1")
    z2 = await _zone(db_session, sku.id, "Z2", type_="assembly")
    foreign = await _zone(db_session, other.id, "Z1")
    v1, v2 = await _vocab(db_session), await _vocab(db_session, kind="to")
    url = f"/api/v2/skus/{sku.id}/object-zones"
    r = await client.put(url, json={"items": [{"vocab_item_id": str(v1.id), "zone_id": z1["id"]},
                                              {"vocab_item_id": str(v2.id), "zone_id": z1["id"]},
                                              {"vocab_item_id": str(v2.id), "zone_id": z2["id"]}]})
    assert r.status_code == 200, r.text
    got = {i["vocab_item_id"]: i["zone_id"] for i in r.json()["items"]}
    assert got == {str(v1.id): z1["id"], str(v2.id): z2["id"]}, "同一請求同一物件以最後一筆為準"

    r = await client.put(url, json={"items": [{"vocab_item_id": str(v1.id), "zone_id": foreign["id"]}]})
    assert r.status_code == 404 and r.json()["error"]["detail"]["resource"] == "zone"
    r = await client.put(url, json={"items": [{"vocab_item_id": str(uuid.uuid4()), "zone_id": z1["id"]}]})
    assert r.status_code == 404 and r.json()["error"]["detail"]["resource"] == "vocab_item"
    retired = await _vocab(db_session)
    retired.is_active = False
    await db_session.commit()
    r = await client.put(url, json={"items": [{"vocab_item_id": str(retired.id), "zone_id": z1["id"]}]})
    assert r.status_code == 404, "停用的物件不能再歸區"

    r = await client.put(url, json={"items": [{"vocab_item_id": str(v1.id), "zone_id": None}]})
    assert [i["vocab_item_id"] for i in r.json()["items"]] == [str(v2.id)]
    # 按 SKU 記住：另一個 SKU 看不到
    assert (await client.get(f"/api/v2/skus/{other.id}/object-zones")).json()["items"] == []


async def test_worksheet_objects_are_deduplicated_with_assignment(client, db_session):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow

    sku = await _sku(db_session)
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status="draft", created_by="IEC141289")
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
    z = await _zone(db_session, sku.id, "Z-FIX", type_="fixture")
    await client.put(f"/api/v2/skus/{sku.id}/object-zones",
                     json={"items": [{"vocab_item_id": str(fixture.id), "zone_id": z["id"]}]})
    r = await client.get(f"/api/v2/worksheets/{ws.id}/objects")
    assert r.status_code == 200, r.text
    objs = {o["name_zh"]: o for o in r.json()["objects"]}
    assert set(objs) == {"白料盒", "治具", "零件"}
    assert objs["治具"]["roles"] == ["from", "to"] and objs["治具"]["row_count"] == 2
    assert objs["治具"]["zone_id"] == z["id"] and objs["白料盒"]["zone_id"] is None
    assert r.json()["objects"][-1]["name_zh"] == "治具", "還沒歸區的排前面"
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/objects")).status_code == 404


# ═════════ 權限 ═════════

async def test_roles(client, db_session, dsx):
    sku = await _sku(db_session)
    viewer = await _user(client, None)
    assert (await client.get(f"/api/v2/skus/{sku.id}/zones", headers=viewer)).status_code == 200
    assert (await client.get(f"/api/v2/skus/{sku.id}/object-zones", headers=viewer)).status_code == 200
    for method, url, body in [
        ("post", f"/api/v2/skus/{sku.id}/zones/sync", None),
        ("put", f"/api/v2/skus/{sku.id}/object-zones", {"items": [{"vocab_item_id": str(uuid.uuid4()), "zone_id": None}]}),
    ]:
        kw = {"headers": viewer} | ({"json": body} if body is not None else {})
        r = await getattr(client, method)(url, **kw)
        assert r.status_code == 403, (method, url, r.text)
    assert dsx.calls == [], "viewer 不會觸發 DSX 呼叫"


# ═════════ migration ═════════

async def test_migration_constraints_and_downgrade_count(client, db_session):
    sku = await _sku(db_session)
    sku_id = sku.id
    z = await _zone(db_session, sku_id, "Z1", center=None)
    with pytest.raises(Exception, match="ck_sku_zones_center_complete"):
        await db_session.execute(text("UPDATE sku_zones SET center_x = 1 WHERE id = :i"), {"i": z["id"]})
    await db_session.rollback()
    with pytest.raises(Exception, match="ck_zone_categories_fixed_codes"):
        await db_session.execute(text(
            "INSERT INTO zone_categories (id, code, name_zh, name_en, created_by) "
            "VALUES (gen_random_uuid(), 'shelf', 'x', 'x', 't')"))
    await db_session.rollback()
    with pytest.raises(Exception, match="uq_sku_zones_sku_code"):
        await _zone(db_session, sku_id, "Z1")
    await db_session.rollback()
    assert (await db_session.execute(text(MIG.SQL_COUNT_BLOCKERS))).scalar_one() >= 1
