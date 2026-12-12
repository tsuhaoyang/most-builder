"""SKU 工作站設置的版本制（ADR-041 §3.5 修訂；契約 dsx-station-layout-contract.md）：真 DB＋真 app；DSX 是測試內的假 ASGI app。

鎖住的事：
- 開 session：沒有版本就請 DSX 開原始工作站；有版本就以最新版（或指定版）的 scene 為底；檢視歷史必須指定版本並且唯讀；
  調整要 analyst、檢視 viewer 即可；DSX 回的 embed_url 不同源就拒絕。
- 擷取：把 DSX 目前的區域、作業員、scene 存成新版本（版本號 1、2、3…，scene 原樣）；內容和最新版相同就不建新版；
  物件歸區依區域編號帶到新版、區域不在了的不帶；唯讀或逾時的 session 不能擷取；DSX 失敗時什麼都不寫。
- 工時表釘版：第一次需要時釘最新版；SKU 出新版後舊工時表不變；改用新版（草稿）補帶歸區並清掉舊建議；凍結版本不能改。
"""
from __future__ import annotations

import uuid

import httpx
import pytest
from _layout_builders import assign, make_layout
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from ddm_v2.models.v2.layout import SkuLayoutVersion
from ddm_v2.services.v2 import dsx_client
from ddm_v2.settings import get_settings

pytestmark = pytest.mark.integration

BASE = "http://dsx.test"


def _zone(code, typ="pick", xyz=(1, 2, 3), name=None, objects=None):
    z = {"code": code, "name": name or code, "type": typ, "center_cm": dict(zip("xyz", xyz, strict=True))}
    if objects:
        z["objects"] = objects
    return z


class FakeDsx:
    """可設定回應的假 DSX：session 存在記憶體；`zones`／`operator` 是「使用者在 DSX 調整後」的場景。"""

    def __init__(self) -> None:
        self.zones: list[dict] = [_zone("Z-PICK", "pick", (40, 10, 90), "拿料", [{"code": "o1", "label_zh": "螺絲"}]),
                                  _zone("Z-FIX", "fixture", (0, 35, 95), "治具")]
        self.operator: dict | None = {"code": "OP-1", "body_center_cm": {"x": 0, "y": 0, "z": 95}}
        self.sessions: dict[str, dict] = {}
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.ready = True
        self.layout_status = 200
        self.create_status = 200
        self.embed_host = "dsx.test"
        self.extra_scene: dict = {}
        self.fixed_session_id: str | None = None
        self.app = FastAPI()

        @self.app.post("/api/v1/sessions")
        async def create(req: Request):
            body = await req.json()
            self.created.append(body)
            if self.create_status != 200:
                return JSONResponse({"detail": "boom"}, status_code=self.create_status)
            sid = self.fixed_session_id or f"s-{len(self.created)}-{uuid.uuid4().hex[:6]}"
            base = body["base"]
            scene = base["scene"] if base["type"] == "scene" else None
            self.sessions[sid] = {"mode": body["mode"], "restored": scene}
            return {"session_id": sid, "embed_url": f"http://{self.embed_host}/embed/{sid}"}

        @self.app.get("/api/v1/sessions/{sid}/layout")
        def layout(sid: str):
            if self.layout_status != 200:
                return JSONResponse({"detail": "x"}, status_code=self.layout_status)
            s = self.sessions.get(sid)
            if s is None:
                return JSONResponse({"detail": "gone"}, status_code=404)
            if not self.ready:
                return {"mode": s["mode"], "ready": False}
            # 唯讀還原的 session 回還原的場景；調整中的 session 回目前場景
            scene = s["restored"] if s["mode"] == "view" and s["restored"] else {
                "fake_scene": 1, "zones": [z["code"] for z in self.zones], **self.extra_scene}
            zones = s["restored"]["_zones"] if s["mode"] == "view" and s["restored"] else self.zones
            scene = {**scene, "_zones": zones}
            return {"mode": s["mode"], "ready": True, "operator": self.operator, "zones": zones, "scene": scene}

        @self.app.delete("/api/v1/sessions/{sid}")
        def close(sid: str):
            self.deleted.append(sid)
            self.sessions.pop(sid, None)
            return JSONResponse(None, status_code=204)


@pytest.fixture
def dsx(monkeypatch):
    fake = FakeDsx()
    monkeypatch.setattr(
        dsx_client, "_make_client",
        lambda timeout_s: httpx.AsyncClient(transport=httpx.ASGITransport(app=fake.app), timeout=timeout_s),
    )
    monkeypatch.setenv("DDM_DSX_INTEGRATION_ENABLED", "1")
    monkeypatch.setenv("DDM_DSX_API_BASE_URL", BASE)
    get_settings.cache_clear()
    yield fake
    get_settings.cache_clear()


async def _sku(db_session):
    from ddm_v2.models.v2.org import Product, Site, Sku

    site = Site(id=uuid.uuid4(), external_code=f"L-{uuid.uuid4().hex[:6]}", name_zh="L")
    db_session.add(site)
    await db_session.flush()
    product = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(product)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=product.id, sku_code=f"S-{uuid.uuid4().hex[:6]}", name_zh="S")
    db_session.add(sku)
    await db_session.commit()
    return sku, site.external_code


async def _ws(db_session, sku, *, status="draft"):
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no=f"v{uuid.uuid4().hex[:6]}", status=status, created_by="IEC141289")
    ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", revision_no=1)
    db_session.add_all([pv, ws])
    await db_session.flush()
    await db_session.commit()
    return ws


async def _vocab(db_session, kind="from"):
    from ddm_v2.models.v2.vocab import WorkVocabItem

    v = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=f"物件{uuid.uuid4().hex[:4]}")
    db_session.add(v)
    await db_session.commit()
    return v


async def _user(client, role: str | None) -> dict:
    emp = f"UT_LY_{(role or 'viewer').upper()}_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users",
                          json={"employee_no": emp, "display_name": emp, "roles": [role] if role else []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


def _code(r) -> str:
    return r.json()["error"]["code"]


async def _open(client, sku_id, mode="edit", version=None, headers=None):
    body = {"mode": mode, **({"layout_version_id": str(version)} if version else {})}
    return await client.post(f"/api/v2/skus/{sku_id}/layout-sessions", json=body, **({"headers": headers} if headers else {}))


async def _capture(client, sku_id, session_id, headers=None):
    body = {"session_id": session_id}
    return await client.post(f"/api/v2/skus/{sku_id}/layouts/capture", json=body, **({"headers": headers} if headers else {}))


async def _count(db_session, sku_id) -> int:
    return (await db_session.execute(
        select(func.count()).select_from(SkuLayoutVersion).where(SkuLayoutVersion.sku_id == sku_id))).scalar_one()


async def _first_version(client, db_session, dsx, sku):
    """走完整條路：開原始工作站 → 擷取成第 1 版。回傳擷取結果。"""
    r = await _open(client, sku.id)
    assert r.status_code == 200, r.text
    r = await _capture(client, sku.id, r.json()["session_id"])
    assert r.status_code == 200, r.text
    return r.json()


# ═════════ 開 session ═════════

async def test_first_session_opens_the_original_station(client, db_session, dsx):
    sku, site_code = await _sku(db_session)
    r = await _open(client, sku.id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "edit" and body["base_version_id"] is None
    assert body["embed_url"] == f"http://dsx.test/embed/{body['session_id']}"
    assert dsx.created == [{"site_code": site_code, "sku_code": sku.sku_code, "mode": "edit",
                            "base": {"type": "original"}}]
    assert (await _open(client, uuid.uuid4())).status_code == 404


async def test_later_sessions_restore_the_stored_scene_and_view_is_read_only(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]["version"]
    dsx.zones.append(_zone("Z-NEW", "tool", (5, 5, 5)))
    v2 = (await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])).json()["detail"]["version"]
    assert v2["version_no"] == 2

    # 調整：以最新版的 scene 為底（原樣送回 DSX）
    r = await _open(client, sku.id)
    assert r.json()["base_version_id"] == v2["id"]
    sent = dsx.created[-1]["base"]
    assert sent["type"] == "scene" and sent["scene"]["zones"] == ["Z-PICK", "Z-FIX", "Z-NEW"]
    # 指定以舊版為底
    r = await _open(client, sku.id, version=v1["id"])
    assert dsx.created[-1]["base"]["scene"]["zones"] == ["Z-PICK", "Z-FIX"] and r.json()["base_version_id"] == v1["id"]
    # 檢視歷史：必須指定版本，且以該版的 scene 還原、唯讀
    r = await _open(client, sku.id, mode="view")
    assert r.status_code == 422 and r.json()["error"]["detail"]["field"] == "layout_version_id"
    r = await _open(client, sku.id, mode="view", version=v1["id"])
    assert r.status_code == 200 and dsx.created[-1]["mode"] == "view"
    assert dsx.created[-1]["base"]["scene"]["zones"] == ["Z-PICK", "Z-FIX"]
    # 別的 SKU 的版本當作不存在
    other, _ = await _sku(db_session)
    r = await _open(client, other.id, mode="view", version=v1["id"])
    assert r.status_code == 404 and _code(r) == "LAYOUT_NOT_FOUND"


async def test_roles_for_sessions_and_reading_versions(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]["version"]
    viewer = await _user(client, None)
    assert (await _open(client, sku.id, headers=viewer)).status_code == 403, "調整要 analyst"
    assert (await _open(client, sku.id, mode="view", version=v1["id"], headers=viewer)).status_code == 200
    assert (await client.get(f"/api/v2/skus/{sku.id}/layouts", headers=viewer)).status_code == 200
    assert (await client.get(f"/api/v2/layouts/{v1['id']}", headers=viewer)).status_code == 200
    assert (await _capture(client, sku.id, "s-1", headers=viewer)).status_code == 403
    assert (await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/s-1", headers=viewer)).status_code == 403
    assert (await client.post(f"/api/v2/worksheets/{uuid.uuid4()}/layout-version", headers=viewer,
                              json={"layout_version_id": v1["id"]})).status_code == 403


async def test_dsx_failures_on_open_are_distinct(client, db_session, dsx, monkeypatch):
    sku, _ = await _sku(db_session)
    dsx.create_status = 500
    r = await _open(client, sku.id)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    dsx.create_status = 409
    r = await _open(client, sku.id)
    assert r.status_code == 409 and _code(r) == "DSX_NOT_READY"
    dsx.create_status = 200
    dsx.embed_host = "evil.test"  # embed_url 不同源：不能讓前端把它放進 iframe
    r = await _open(client, sku.id)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    monkeypatch.setenv("DDM_DSX_INTEGRATION_ENABLED", "0")
    get_settings.cache_clear()
    r = await _open(client, sku.id)
    assert r.status_code == 503 and _code(r) == "DSX_DISABLED"


# ═════════ 擷取 ═════════

async def test_capture_stores_a_version_and_dedupes_identical_content(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    got = await _first_version(client, db_session, dsx, sku)
    assert got["unchanged"] is False and got["based_on_latest"] is True
    v, zones = got["detail"]["version"], got["detail"]["zones"]
    assert (v["version_no"], v["base_version_id"], v["zone_count"]) == (1, None, 2)
    assert v["operator"] == {"code": "OP-1", "x": 0.0, "y": 0.0, "z": 95.0}
    by = {z["dsx_zone_code"]: z for z in zones}
    assert by["Z-PICK"]["center"] == {"x": 40.0, "y": 10.0, "z": 90.0} and by["Z-PICK"]["name"] == "拿料"
    assert by["Z-PICK"]["dsx_objects"] == [{"code": "o1", "label_zh": "螺絲"}]
    cats = {c["id"]: c["code"] for c in (await client.get("/api/v2/zone-categories")).json()}
    assert cats[by["Z-FIX"]["category_id"]] == "fixture"
    # scene 原樣保存
    stored = (await db_session.execute(select(SkuLayoutVersion).where(SkuLayoutVersion.id == uuid.UUID(v["id"])))).scalar_one()
    assert stored.scene["fake_scene"] == 1 and stored.scene["zones"] == ["Z-PICK", "Z-FIX"] and stored.scene_bytes > 0

    # DSX 沒有任何變動 → 不建新版，回最新版
    r = await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])
    assert r.status_code == 200 and r.json()["unchanged"] is True and r.json()["detail"]["version"]["id"] == v["id"]
    assert await _count(db_session, sku.id) == 1
    # 動一下座標 → 新版（版本號遞增、記錄以哪一版為底）
    dsx.zones[0]["center_cm"]["x"] = 41
    r = await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])
    v2 = r.json()["detail"]["version"]
    assert r.json()["unchanged"] is False and (v2["version_no"], v2["base_version_id"]) == (2, v["id"])
    listed = (await client.get(f"/api/v2/skus/{sku.id}/layouts")).json()["versions"]
    assert [x["version_no"] for x in listed] == [2, 1], "新的在前"
    assert "scene" not in listed[0] and "scene" not in (await client.get(f"/api/v2/layouts/{v2['id']}")).json()["version"]
    # 舊版不受影響
    old = (await client.get(f"/api/v2/layouts/{v['id']}")).json()["zones"]
    assert {z["dsx_zone_code"]: z["center"]["x"] for z in old}["Z-PICK"] == 40.0


async def test_capture_carries_assignments_by_zone_code_and_reports_the_dropped(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]
    z = {x["dsx_zone_code"]: x["id"] for x in v1["zones"]}
    a, b = await _vocab(db_session), await _vocab(db_session, "to")
    r = await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(a.id), "zone_id": z["Z-PICK"]}, {"vocab_item_id": str(b.id), "zone_id": z["Z-FIX"]}]})
    assert r.status_code == 200, r.text
    del dsx.zones[1]  # DSX 把治具區拿掉了
    dsx.zones.append(_zone("Z-NEW", "assembly", (0, 40, 85)))
    r = await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])
    out = r.json()
    assert (out["carried_assignments"], out["dropped_assignments"]) == (1, 1)
    z2 = {x["dsx_zone_code"]: x["id"] for x in out["detail"]["zones"]}
    # 新版的歸區：Z-PICK 的物件跟著過來（指向新版自己的區域），Z-FIX 的掉了
    from ddm_v2.models.v2.zone import SkuObjectZone

    rows = (await db_session.execute(select(SkuObjectZone).where(
        SkuObjectZone.layout_version_id == uuid.UUID(out["detail"]["version"]["id"])))).scalars().all()
    assert {(r_.vocab_item_id, r_.zone_id) for r_ in rows} == {(a.id, uuid.UUID(z2["Z-PICK"]))}
    # 舊版的歸區原樣還在
    old_rows = (await db_session.execute(select(SkuObjectZone).where(
        SkuObjectZone.layout_version_id == uuid.UUID(v1["version"]["id"])))).scalars().all()
    assert len(old_rows) == 2


async def test_capture_flags_a_base_that_is_not_the_latest(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    await _first_version(client, db_session, dsx, sku)
    s_a = (await _open(client, sku.id)).json()["session_id"]   # 甲、乙都以第 1 版為底
    s_b = (await _open(client, sku.id)).json()["session_id"]
    dsx.zones[0]["center_cm"]["x"] = 50
    r = await _capture(client, sku.id, s_a)
    assert r.json()["based_on_latest"] is True and r.json()["detail"]["version"]["version_no"] == 2
    dsx.zones[0]["center_cm"]["x"] = 60
    r = await _capture(client, sku.id, s_b)
    assert r.status_code == 200 and r.json()["based_on_latest"] is False, "乙的底已經不是最新版，但仍可存"
    assert r.json()["detail"]["version"]["version_no"] == 3


async def test_capture_refuses_read_only_expired_and_broken_sessions_and_writes_nothing(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]["version"]
    view = (await _open(client, sku.id, mode="view", version=v1["id"])).json()["session_id"]
    r = await _capture(client, sku.id, view)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_READ_ONLY"
    r = await _capture(client, sku.id, "s-nope")
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    edit = (await _open(client, sku.id)).json()["session_id"]
    dsx.ready = False
    r = await _capture(client, sku.id, edit)
    assert r.status_code == 409 and _code(r) == "DSX_NOT_READY"
    dsx.ready = True
    dsx.layout_status = 500
    r = await _capture(client, sku.id, edit)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    dsx.layout_status = 200
    dsx.zones.append(_zone("Z-BAD", "shelf"))  # 未知類型：整份拒絕，不收一半
    r = await _capture(client, sku.id, edit)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    dsx.zones.pop()
    dsx.extra_scene = {"blob": "x" * (dsx_client.MAX_SCENE_BYTES + 1)}
    r = await _capture(client, sku.id, edit)
    assert r.status_code == 502, "scene 超過 1 MB 整份拒絕"
    assert await _count(db_session, sku.id) == 1, "失敗都沒有寫入"
    assert (await _capture(client, sku.id, "bad/id")).status_code == 422


async def test_close_session_goes_to_dsx_once_and_only_for_the_right_sku(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    other, _ = await _sku(db_session)
    sid = (await _open(client, sku.id)).json()["session_id"]
    # 別的 SKU 不能關這個 session（MOST 記了它屬於哪個 SKU），DSX 完全沒被呼叫
    r = await client.delete(f"/api/v2/skus/{other.id}/layout-sessions/{sid}")
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED" and dsx.deleted == []
    assert (await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/{sid}")).status_code == 204
    assert dsx.deleted == [sid]
    # 已關閉：MOST 不再認得，也不再打 DSX
    r = await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/{sid}")
    assert r.status_code == 409 and dsx.deleted == [sid]
    assert (await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/never-opened")).status_code == 409
    assert (await client.delete(f"/api/v2/skus/{uuid.uuid4()}/layout-sessions/{sid}")).status_code == 404


async def test_a_session_cannot_be_captured_into_another_sku(client, db_session, dsx):
    """session 屬於哪個 SKU 由 MOST 記；拿 A 的 session 去擷取成 B 的版本會被擋，而且什麼都不寫。"""
    sku_a, _ = await _sku(db_session)
    sku_b, _ = await _sku(db_session)
    sid = (await _open(client, sku_a.id)).json()["session_id"]
    r = await _capture(client, sku_b.id, sid)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    assert await _count(db_session, sku_b.id) == 0 and await _count(db_session, sku_a.id) == 0
    assert (await _capture(client, sku_a.id, sid)).status_code == 200
    assert await _count(db_session, sku_a.id) == 1
    # 前端不能指定底：擷取只認開 session 時記下的
    r = await client.post(f"/api/v2/skus/{sku_a.id}/layouts/capture",
                          json={"session_id": sid, "base_version_id": str(uuid.uuid4())})
    assert r.status_code == 422


async def test_sessions_per_user_are_capped(client, db_session, dsx, monkeypatch):
    from ddm_v2.services.v2 import layout_service

    monkeypatch.setattr(layout_service, "MAX_SESSIONS_PER_USER", 2)
    sku, _ = await _sku(db_session)
    other_user = await _user(client, "analyst")
    assert (await _open(client, sku.id)).status_code == 200
    assert (await _open(client, sku.id)).status_code == 200
    r = await _open(client, sku.id)
    assert r.status_code == 429 and _code(r) == "RATE_LIMITED" and len(dsx.created) == 2, "超過上限就不再打 DSX"
    assert (await _open(client, sku.id, headers=other_user)).status_code == 200, "上限是每人"
    # 關掉一個就能再開
    sid = (await _open(client, sku.id, headers=other_user)).json()["session_id"]
    assert (await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/{sid}", headers=other_user)).status_code == 204


@pytest.mark.parametrize("sid", ["..", ".", "a/b", "a%2Fb", "-x/../y", "x" * 201])
async def test_session_ids_that_could_walk_the_dsx_path_are_rejected(client, db_session, dsx, sid):
    sku, _ = await _sku(db_session)
    assert (await _capture(client, sku.id, sid)).status_code == 422
    # 有些寫法連 HTTP 客戶端都會先正規化成別的路徑；重點是不會變成 500，也沒有任何請求送到 DSX
    assert (await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/{sid}")).status_code < 500
    assert dsx.deleted == []


async def test_dsx_cannot_hand_back_a_path_walking_session_id(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    dsx.fixed_session_id = ".."
    r = await _open(client, sku.id)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"


# ═════════ 工時表釘版 ═════════

async def test_worksheet_pins_the_latest_on_first_use_and_stays_when_the_sku_gets_a_new_version(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    r = await client.get(f"/api/v2/worksheets/{ws.id}/layout")
    assert r.status_code == 200 and r.json()["layout"] is None and r.json()["is_latest"] is True
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]["version"]
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"]["version"]["id"] == v1["id"] and r["is_latest"] is True, "第一次用到時釘當時的最新版"
    assert len(r["layout"]["zones"]) == 2

    dsx.zones[0]["center_cm"]["x"] = 70
    v2 = (await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])).json()["detail"]["version"]
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"]["version"]["id"] == v1["id"], "SKU 出新版，舊工時表不自動變"
    assert r["is_latest"] is False and r["latest_version_id"] == v2["id"]
    # 新建的工時表釘新版
    ws2 = await _ws(db_session, sku)
    assert (await client.get(f"/api/v2/worksheets/{ws2.id}/layout")).json()["layout"]["version"]["id"] == v2["id"]


async def test_frozen_worksheet_is_not_pinned_by_reading(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    await _first_version(client, db_session, dsx, sku)
    ws = await _ws(db_session, sku, status="approved")
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"] is not None  # 讀得到最新版
    await db_session.refresh(ws)
    assert ws.layout_version_id is None, "已凍結的版本不寫入釘版"


async def test_assignments_are_shared_by_the_version_so_only_drafts_can_change_them(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]
    frozen = await _ws(db_session, sku, status="approved")
    z = v1["zones"][0]["id"]
    obj = await _vocab(db_session)
    r = await client.put(f"/api/v2/worksheets/{frozen.id}/object-zones",
                         json={"items": [{"vocab_item_id": str(obj.id), "zone_id": z}]})
    assert r.status_code == 409, "凍結版本不能改歸區（歸區是同一版共用的資料）"
    assert (await client.get(f"/api/v2/worksheets/{frozen.id}/object-zones")).status_code == 200
    draft = await _ws(db_session, sku)
    assert (await client.put(f"/api/v2/worksheets/{draft.id}/object-zones",
                             json={"items": [{"vocab_item_id": str(obj.id), "zone_id": z}]})).status_code == 200


async def test_zone_objects_names_and_nul_in_dsx_data_are_rejected_not_stored(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    sid = (await _open(client, sku.id)).json()["session_id"]
    dsx.zones[0]["name"] = "x" * 500
    r = await _capture(client, sku.id, sid)
    assert r.status_code == 502, "過長的名稱整份拒絕（不默默改成編號）"
    dsx.zones[0]["name"] = "拿料"
    dsx.extra_scene = {"note": "a\u0000b"}
    r = await _capture(client, sku.id, sid)
    assert r.status_code == 502, "scene 裡的 NUL 資料庫不收，先擋"
    dsx.extra_scene = {}
    dsx.zones[0]["name"] = "拿\u0000料"
    assert (await _capture(client, sku.id, sid)).status_code == 502
    assert await _count(db_session, sku.id) == 0


async def test_repin_carries_missing_assignments_clears_suggestions_and_needs_a_draft(client, db_session, dsx):
    from ddm_v2.models.v2.distance import WiRowDistanceSuggestion

    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]
    z1 = {x["dsx_zone_code"]: x["id"] for x in v1["zones"]}
    a, b = await _vocab(db_session), await _vocab(db_session, "to")
    assert (await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(a.id), "zone_id": z1["Z-PICK"]}, {"vocab_item_id": str(b.id), "zone_id": z1["Z-FIX"]}]}
    )).status_code == 200
    dsx.zones[0]["center_cm"]["x"] = 70
    v2 = (await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])).json()
    assert v2["carried_assignments"] == 2
    z2 = {x["dsx_zone_code"]: x["id"] for x in v2["detail"]["zones"]}
    # 在舊版（工時表釘住的）又歸了一個物件：新版沒有它，改用新版時補帶過去
    c = await _vocab(db_session)
    assert (await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(c.id), "zone_id": z1["Z-FIX"]}]})).status_code == 200
    # 舊版已存的建議：改用新版後要清掉
    db_session.add(WiRowDistanceSuggestion(
        id=uuid.uuid4(), worksheet_id=ws.id, wi_row_id=uuid.uuid4(), slot="a0", status="unavailable",
        reason="not_assigned", endpoints={}, threshold_cm=70, person_offset_cm=[0, 0, 95], computed_by="t"))
    await db_session.commit()

    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": v2["detail"]["version"]["id"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["unchanged"] is False and (out["carried_assignments"], out["dropped_assignments"]) == (1, 0)
    assert out["layout"]["layout"]["version"]["id"] == v2["detail"]["version"]["id"] and out["layout"]["is_latest"] is True
    got = {i["vocab_item_id"]: i["zone_id"] for i in
           (await client.get(f"/api/v2/worksheets/{ws.id}/object-zones")).json()["items"]}
    assert got == {str(a.id): z2["Z-PICK"], str(b.id): z2["Z-FIX"], str(c.id): z2["Z-FIX"]}
    assert (await db_session.execute(select(func.count()).select_from(WiRowDistanceSuggestion).where(
        WiRowDistanceSuggestion.worksheet_id == ws.id))).scalar_one() == 0
    again = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version",
                              json={"layout_version_id": v2["detail"]["version"]["id"]})
    assert again.json()["unchanged"] is True
    # 別的 SKU 的版本不行；找不到的工時表 404
    other, _ = await _sku(db_session)
    ov = (await make_layout(db_session, other.id, [("Z", "pick", (1, 1, 1))]))[0]
    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": str(ov.id)})
    assert r.status_code == 404 and _code(r) == "LAYOUT_NOT_FOUND"
    r = await client.post(f"/api/v2/worksheets/{uuid.uuid4()}/layout-version", json={"layout_version_id": v2["detail"]["version"]["id"]})
    assert r.status_code == 404
    # 凍結的版本不能改用
    frozen = await _ws(db_session, sku, status="approved")
    r = await client.post(f"/api/v2/worksheets/{frozen.id}/layout-version", json={"layout_version_id": v2["detail"]["version"]["id"]})
    assert r.status_code == 409, r.text


async def test_distance_uses_the_pinned_version_not_the_latest(client, db_session, dsx):
    """算距離用工時表釘住的版本；SKU 出新版後舊工時表重算不變，改用新版後才變。"""
    from ddm_v2.models.v2.worksheet import MostWorksheet
    from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    sku, _ = await _sku(db_session)
    rs = await get_active_rule_set(db_session)
    ws = await _ws(db_session, sku)
    await db_session.execute(MostWorksheet.__table__.update().where(MostWorksheet.id == ws.id).values(
        default_rule_set_id=rs.id, modeling_policy_version_id=MODELING_FACTORY_V1_ID,
        level_policy_version_id=LEVEL_FACTORY_V1_ID))
    await db_session.commit()
    v1, zs1 = await make_layout(db_session, sku.id, [("A", "pick", (0, 40, 110)), ("B", "fixture", (0, 20, 100))],
                                operator=(0, 0, 110))
    frm, to = await _vocab(db_session), await _vocab(db_session, "to")
    assign(db_session, v1.id, frm.id, zs1["A"].id)
    assign(db_session, v1.id, to.id, zs1["B"].id)
    await db_session.commit()
    row = {"id": str(uuid.uuid4()), "seq_no": 1, "hand": "RH", "frequency": 1, "narrative": "r",
           "from_vocab_id": str(frm.id), "to_vocab_id": str(to.id),
           "cycle": {"seq": "GM", "rule_set_code": rs.code, "a0": {"reach_cm": 5}, "g2": {"g_code": "g_grasp"},
                     "a3": {"reach_cm": 5}, "p5": {"p_base_code": "p_place_none"}},
           "level": {"ascription": "main", "level": "1"}}
    r = await client.put(f"/api/v2/worksheets/{ws.id}", json={"rows": [row], "base_revision": 1})
    assert r.status_code == 200, r.text

    async def a3() -> tuple[float, str]:
        r = await client.post(f"/api/v2/worksheets/{ws.id}/distance-suggestions/compute")
        assert r.status_code == 200, r.text
        s = next(x for x in r.json()["items"] if x["slot"] == "a3")
        return s["distance_cm"], s["layout_version_id"]

    assert await a3() == (22.4, str(v1.id))
    # SKU 出新版：B 搬遠了。舊工時表仍用第 1 版
    v2, zs2 = await make_layout(db_session, sku.id, [("A", "pick", (0, 40, 110)), ("B", "fixture", (0, 100, 100))],
                                operator=(0, 0, 110))
    assign(db_session, v2.id, frm.id, zs2["A"].id)
    assign(db_session, v2.id, to.id, zs2["B"].id)
    await db_session.commit()
    assert await a3() == (22.4, str(v1.id))
    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": str(v2.id)})
    assert r.status_code == 200
    d, vid = await a3()
    assert vid == str(v2.id) and d == pytest.approx(((100 - 40) ** 2 + 10**2) ** 0.5, abs=0.1)


async def test_save_as_copy_keeps_the_same_layout_version(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, sku))["detail"]["version"]
    assert (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()["layout"]["version"]["id"] == v1["id"]
    dsx.zones[0]["center_cm"]["x"] = 99
    (await _capture(client, sku.id, (await _open(client, sku.id)).json()["session_id"])).raise_for_status()
    r = await client.post(f"/api/v2/worksheets/{ws.id}/clone")
    assert r.status_code in (200, 201), r.text
    new_id = r.json()["new_worksheet_id"]
    assert (await client.get(f"/api/v2/worksheets/{new_id}/layout")).json()["layout"]["version"]["id"] == v1["id"]
