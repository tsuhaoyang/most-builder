"""SKU 工作站設置的版本制（ADR-041 §3.5 修訂；契約 dsx-station-layout-contract.md）：真 DB＋真 app；DSX 是測試內的假 ASGI app。

鎖住的事：
- 開 session（以工時表版本為範圍，ADR-047 D2、D5）：沒釘版就請 DSX 開原始工作站；釘了版就以自己釘住（或指定、自己名下）的版本的 scene 為底；檢視歷史必須指定版本並且唯讀；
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
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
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
        self.layout_gets: list[str] = []
        self.ready = True
        self.layout_status = 200
        self.create_status = 200
        self.embed_host = "dsx.test"
        self.extra_scene: dict = {}
        self.fixed_session_id: str | None = None
        self.on_layout = None  # async callable：DSX 回 layout 之前執行（模擬「等 DSX 期間」別處發生的事）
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
        async def layout(sid: str):
            self.layout_gets.append(sid)
            if self.on_layout is not None:
                await self.on_layout()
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


async def _open(client, ws_id, mode="edit", version=None, headers=None):
    body = {"mode": mode, **({"layout_version_id": str(version)} if version else {})}
    return await client.post(f"/api/v2/worksheets/{ws_id}/layout-sessions", json=body, **({"headers": headers} if headers else {}))


async def _capture(client, ws_id, session_id, headers=None):
    body = {"session_id": session_id}
    return await client.post(f"/api/v2/worksheets/{ws_id}/layouts/capture", json=body, **({"headers": headers} if headers else {}))


async def _close(client, ws_id, session_id, headers=None):
    return await client.delete(f"/api/v2/worksheets/{ws_id}/layout-sessions/{session_id}", **({"headers": headers} if headers else {}))


async def _count(db_session, sku_id) -> int:
    return (await db_session.execute(
        select(func.count()).select_from(SkuLayoutVersion).where(SkuLayoutVersion.sku_id == sku_id))).scalar_one()


async def _count_ws(db_session, ws) -> int:
    return (await db_session.execute(
        select(func.count()).select_from(SkuLayoutVersion).where(SkuLayoutVersion.process_version_id == ws.process_version_id)
    )).scalar_one()


async def _capture_new(client, ws_id, headers=None):
    """開 edit session 再擷取，回傳 response。"""
    r = await _open(client, ws_id, headers=headers)
    assert r.status_code == 200, r.text
    return await _capture(client, ws_id, r.json()["session_id"], headers=headers)


async def _first_version(client, db_session, dsx, ws):
    """走完整條路：開原始工作站 → 擷取成第 1 版（擷取自動釘版）。回傳擷取結果。"""
    r = await _capture_new(client, ws.id)
    assert r.status_code == 200, r.text
    return r.json()


async def _pinned_id(client, ws_id) -> str | None:
    lay = (await client.get(f"/api/v2/worksheets/{ws_id}/layout")).json()["layout"]
    return lay["version"]["id"] if lay else None


# ═════════ 開 session ═════════

async def test_first_session_opens_the_original_station(client, db_session, dsx):
    from ddm_v2.models.v2.layout import LayoutSession

    sku, site_code = await _sku(db_session)
    ws = await _ws(db_session, sku)
    r = await _open(client, ws.id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "edit" and body["base_version_id"] is None
    assert body["embed_url"] == f"http://dsx.test/embed/{body['session_id']}"
    assert dsx.created == [{"site_code": site_code, "sku_code": sku.sku_code, "mode": "edit",
                            "base": {"type": "original"}}]
    # MOST 記下這個 session 屬於哪個工時表版本、誰開的（ADR-047 D5）
    row = (await db_session.execute(select(LayoutSession).where(LayoutSession.session_id == body["session_id"]))).scalar_one()
    assert row.process_version_id == ws.process_version_id and row.sku_id == sku.id and row.created_by
    assert (await _open(client, uuid.uuid4())).status_code == 404


async def test_unpinned_worksheet_starts_from_the_original_even_when_the_sku_has_layouts(client, db_session, dsx):
    """ADR-047 D2：同 SKU 別份工時表（或孤兒）有設置也不影響；沒釘版一律以原始工作站為底。"""
    sku, _ = await _sku(db_session)
    ws_a, ws_b = await _ws(db_session, sku), await _ws(db_session, sku)
    await _first_version(client, db_session, dsx, ws_a)
    await make_layout(db_session, sku.id, [("ORPHAN", "pick", (1, 1, 1))])
    r = await _open(client, ws_b.id)
    assert r.status_code == 200 and r.json()["base_version_id"] is None
    assert dsx.created[-1]["base"] == {"type": "original"}


async def test_later_sessions_restore_the_own_pinned_scene_and_view_is_read_only(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]["version"]
    dsx.zones.append(_zone("Z-NEW", "tool", (5, 5, 5)))
    v2 = (await _capture_new(client, ws.id)).json()["detail"]["version"]
    assert v2["version_no"] == 2 and await _pinned_id(client, ws.id) == v2["id"]

    # 調整：以自己釘住的版本的 scene 為底（原樣送回 DSX）
    r = await _open(client, ws.id)
    assert r.json()["base_version_id"] == v2["id"]
    sent = dsx.created[-1]["base"]
    assert sent["type"] == "scene" and sent["scene"]["zones"] == ["Z-PICK", "Z-FIX", "Z-NEW"]
    # 指定以自己名下的舊版為底
    r = await _open(client, ws.id, version=v1["id"])
    assert dsx.created[-1]["base"]["scene"]["zones"] == ["Z-PICK", "Z-FIX"] and r.json()["base_version_id"] == v1["id"]
    # 手動改釘舊版後，底是釘住的那版（不是最新版）
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": v1["id"]})).status_code == 200
    r = await _open(client, ws.id)
    assert r.json()["base_version_id"] == v1["id"]
    # 檢視歷史：必須指定版本，且以該版的 scene 還原、唯讀
    r = await _open(client, ws.id, mode="view")
    assert r.status_code == 422 and r.json()["error"]["detail"]["field"] == "layout_version_id"
    r = await _open(client, ws.id, mode="view", version=v2["id"])
    assert r.status_code == 200 and dsx.created[-1]["mode"] == "view"
    assert dsx.created[-1]["base"]["scene"]["zones"] == ["Z-PICK", "Z-FIX", "Z-NEW"]
    # 別份工時表（同 SKU）、別的 SKU 的版本都當作不存在
    other_ws = await _ws(db_session, sku)
    for mode in ("view", "edit"):
        r = await _open(client, other_ws.id, mode=mode, version=v1["id"])
        assert r.status_code == 404 and _code(r) == "LAYOUT_NOT_FOUND", mode
    other_sku, _ = await _sku(db_session)
    other_ws2 = await _ws(db_session, other_sku)
    r = await _open(client, other_ws2.id, mode="view", version=v1["id"])
    assert r.status_code == 404 and _code(r) == "LAYOUT_NOT_FOUND"
    # 探測：別份工時表的版本、不存在的版本，錯誤形狀完全相同（不帶 reason、不帶版本 id）
    probe = await _open(client, other_ws.id, mode="view", version=v1["id"])
    ghost = await _open(client, other_ws.id, mode="view", version=uuid.uuid4())
    assert probe.status_code == ghost.status_code == 404
    assert probe.json()["error"] == ghost.json()["error"], "別份工時表的版本與不存在的版本，回應完全相同"
    assert probe.json()["error"]["detail"] == {"code": "LAYOUT_NOT_FOUND"}
    assert v1["id"] not in probe.text and "reason" not in probe.text


async def test_edit_session_on_a_frozen_worksheet_is_refused_but_view_of_its_own_is_allowed(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    frozen = await _ws(db_session, sku, status="approved")
    v, _ = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1))], worksheet_id=frozen.id)
    n = len(dsx.created)
    r = await _open(client, frozen.id)
    assert r.status_code == 409 and _code(r) == "CONFLICT" and len(dsx.created) == n, "凍結版本不開 edit，也不呼叫 DSX"
    assert (await _open(client, frozen.id, mode="view", version=v.id)).status_code == 200


async def test_roles_for_sessions_and_reading_versions(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]["version"]
    viewer = await _user(client, None)
    # viewer 看不到別人的草稿（Q2 改判 2026-12-29）：這份草稿的所有 layout 端點都是 404，守門先於角色門檻
    assert (await _open(client, ws.id, headers=viewer)).status_code == 404
    assert (await _open(client, ws.id, mode="view", version=v1["id"], headers=viewer)).status_code == 404
    assert (await client.get(f"/api/v2/skus/{sku.id}/layouts", headers=viewer)).status_code == 200
    assert (await client.get(f"/api/v2/layouts/{v1['id']}", headers=viewer)).status_code == 404
    assert (await _capture(client, ws.id, "s-1", headers=viewer)).status_code == 404
    assert (await _close(client, ws.id, "s-1", headers=viewer)).status_code == 404
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", headers=viewer,
                              json={"layout_version_id": v1["id"]})).status_code == 404


async def test_dsx_failures_on_open_are_distinct(client, db_session, dsx, monkeypatch):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    dsx.create_status = 500
    r = await _open(client, ws.id)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    dsx.create_status = 409
    r = await _open(client, ws.id)
    assert r.status_code == 409 and _code(r) == "DSX_NOT_READY"
    dsx.create_status = 200
    dsx.embed_host = "evil.test"  # embed_url 不同源：不能讓前端把它放進 iframe
    r = await _open(client, ws.id)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    monkeypatch.setenv("DDM_DSX_INTEGRATION_ENABLED", "0")
    get_settings.cache_clear()
    r = await _open(client, ws.id)
    assert r.status_code == 503 and _code(r) == "DSX_DISABLED"


async def test_deprecated_sku_session_and_capture_paths_answer_410_with_the_new_path(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    for r in (await client.post(f"/api/v2/skus/{sku.id}/layout-sessions", json={"mode": "edit"}),
              await client.delete(f"/api/v2/skus/{sku.id}/layout-sessions/s-1"),
              await client.post(f"/api/v2/skus/{sku.id}/layouts/capture", json={"session_id": "s-1"})):
        assert r.status_code == 410 and _code(r) == "LAYOUT_MOVED", r.text
        assert "/worksheets/" in r.json()["error"]["detail"]["use"]
    assert dsx.created == [] and dsx.deleted == []
    viewer = await _user(client, None)
    assert (await client.post(f"/api/v2/skus/{sku.id}/layouts/capture", json={"session_id": "s-1"},
                              headers=viewer)).status_code == 403, "舊路徑的權限檢查仍在"
    # 不收 body、不驗格式：沒 body、亂格式的 id 也一律 410；權限先於 410
    for r in (await client.post(f"/api/v2/skus/{sku.id}/layouts/capture"),
              await client.post("/api/v2/skus/not-a-uuid/layout-sessions", content=b"{bad json"),
              await client.delete("/api/v2/skus/not-a-uuid/layout-sessions/!!bad!!")):
        assert r.status_code == 410 and _code(r) == "LAYOUT_MOVED", r.text
    for r in (await client.post(f"/api/v2/skus/{sku.id}/layout-sessions", headers=viewer),
              await client.delete("/api/v2/skus/not-a-uuid/layout-sessions/!!bad!!", headers=viewer)):
        assert r.status_code == 403, "沒權限先回 403，不是 410"


# ═════════ 擷取 ═════════

async def test_capture_stores_a_version_pins_it_and_dedupes_identical_content(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    got = await _first_version(client, db_session, dsx, ws)
    assert got["unchanged"] is False and got["based_on_latest"] is True
    v, zones = got["detail"]["version"], got["detail"]["zones"]
    assert (v["version_no"], v["base_version_id"], v["zone_count"]) == (1, None, 2)
    assert v["operator"] == {"code": "OP-1", "x": 0.0, "y": 0.0, "z": 95.0}
    by = {z["dsx_zone_code"]: z for z in zones}
    assert by["Z-PICK"]["center"] == {"x": 40.0, "y": 10.0, "z": 90.0} and by["Z-PICK"]["name"] == "拿料"
    assert by["Z-PICK"]["dsx_objects"] == [{"code": "o1", "label_zh": "螺絲"}]
    cats = {c["id"]: c["code"] for c in (await client.get("/api/v2/zone-categories")).json()}
    assert cats[by["Z-FIX"]["category_id"]] == "fixture"
    # scene 原樣保存；版本掛在這份工時表版本上
    stored = (await db_session.execute(select(SkuLayoutVersion).where(SkuLayoutVersion.id == uuid.UUID(v["id"])))).scalar_one()
    assert stored.scene["fake_scene"] == 1 and stored.scene["zones"] == ["Z-PICK", "Z-FIX"] and stored.scene_bytes > 0
    assert stored.process_version_id == ws.process_version_id
    # 擷取自動釘版（不必另外按「改用新版」）
    assert await _pinned_id(client, ws.id) == v["id"]

    # DSX 沒有任何變動 → 不建新版，回最新版
    r = await _capture_new(client, ws.id)
    assert r.status_code == 200 and r.json()["unchanged"] is True and r.json()["detail"]["version"]["id"] == v["id"]
    assert await _count(db_session, sku.id) == 1
    # 動一下座標 → 新版（版本號遞增、記錄以哪一版為底、自動釘到新版）
    dsx.zones[0]["center_cm"]["x"] = 41
    r = await _capture_new(client, ws.id)
    v2 = r.json()["detail"]["version"]
    assert r.json()["unchanged"] is False and (v2["version_no"], v2["base_version_id"]) == (2, v["id"])
    assert await _pinned_id(client, ws.id) == v2["id"]
    listed = (await client.get(f"/api/v2/worksheets/{ws.id}/layouts")).json()["versions"]
    assert [x["version_no"] for x in listed] == [2, 1], "新的在前"
    assert "scene" not in listed[0] and "scene" not in (await client.get(f"/api/v2/layouts/{v2['id']}")).json()["version"]
    # 舊版不受影響
    old = (await client.get(f"/api/v2/layouts/{v['id']}")).json()["zones"]
    assert {z["dsx_zone_code"]: z["center"]["x"] for z in old}["Z-PICK"] == 40.0


async def test_unchanged_capture_pins_the_worksheets_own_latest_when_it_was_not_pinned(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    r = await _capture_new(client, ws.id)
    v1 = r.json()["detail"]["version"]
    await db_session.execute(MostWorksheet.__table__.update().where(MostWorksheet.id == ws.id).values(layout_version_id=None))
    await db_session.commit()
    assert await _pinned_id(client, ws.id) is None
    r = await _capture_new(client, ws.id)
    assert r.json()["unchanged"] is True and r.json()["repinned"] is True, "內容沒變但改釘"
    assert await _pinned_id(client, ws.id) == v1["id"]
    r = await _capture_new(client, ws.id)
    assert r.json()["unchanged"] is True and r.json()["repinned"] is False, "已釘這一版：沒有改釘"


async def test_two_worksheets_of_one_sku_capture_independently(client, db_session, dsx):
    """ADR-047 D1：同 SKU 兩份工時表各自擷取、版本號各自從 1 開始、互不出現、互不改釘。"""
    sku, _ = await _sku(db_session)
    ws_a, ws_b = await _ws(db_session, sku), await _ws(db_session, sku)
    a1 = (await _first_version(client, db_session, dsx, ws_a))["detail"]["version"]
    dsx.zones[0]["center_cm"]["x"] = 55
    b1 = (await _first_version(client, db_session, dsx, ws_b))["detail"]["version"]
    assert (a1["version_no"], b1["version_no"]) == (1, 1) and a1["id"] != b1["id"]
    assert dsx.created[-1]["base"] == {"type": "original"}, "B 沒釘版：不以 A 的設置為底"
    dsx.zones[0]["center_cm"]["x"] = 56
    a2 = (await _capture_new(client, ws_a.id)).json()["detail"]["version"]
    assert a2["version_no"] == 2 and a2["base_version_id"] == a1["id"]
    assert await _pinned_id(client, ws_a.id) == a2["id"] and await _pinned_id(client, ws_b.id) == b1["id"]
    la = (await client.get(f"/api/v2/worksheets/{ws_a.id}/layouts")).json()["versions"]
    lb = (await client.get(f"/api/v2/worksheets/{ws_b.id}/layouts")).json()["versions"]
    assert [v["version_no"] for v in la] == [2, 1] and [v["id"] for v in lb] == [b1["id"]]
    assert await _count_ws(db_session, ws_a) == 2 and await _count_ws(db_session, ws_b) == 1


async def test_capture_carries_assignments_by_zone_code_and_reports_the_dropped(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]  # 自動釘版
    z = {x["dsx_zone_code"]: x["id"] for x in v1["zones"]}
    a, b = await _vocab(db_session), await _vocab(db_session, "to")
    r = await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(a.id), "zone_id": z["Z-PICK"]}, {"vocab_item_id": str(b.id), "zone_id": z["Z-FIX"]}]})
    assert r.status_code == 200, r.text
    del dsx.zones[1]  # DSX 把治具區拿掉了
    dsx.zones.append(_zone("Z-NEW", "pick", (0, 40, 85)))
    r = await _capture_new(client, ws.id)
    out = r.json()
    assert (out["carried_assignments"], out["dropped_assignments"]) == (1, 1), "自動釘版的補帶不重複計數"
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
    got = {i["vocab_item_id"]: i["zone_id"] for i in (await client.get(f"/api/v2/worksheets/{ws.id}/object-zones")).json()["items"]}
    assert got == {str(a.id): z2["Z-PICK"]}, "工時表已改釘新版，步驟 3 讀到的是新版的歸區"


async def test_capture_clears_stored_distance_suggestions_of_the_worksheet(client, db_session, dsx):
    from ddm_v2.models.v2.distance import WiRowDistanceSuggestion

    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    await _first_version(client, db_session, dsx, ws)
    db_session.add(WiRowDistanceSuggestion(
        id=uuid.uuid4(), worksheet_id=ws.id, wi_row_id=uuid.uuid4(), slot="a0", status="unavailable",
        reason="not_assigned", endpoints={}, threshold_cm=70, person_offset_cm=[0, 0, 95], computed_by="t"))
    await db_session.commit()
    dsx.zones[0]["center_cm"]["x"] = 77
    assert (await _capture_new(client, ws.id)).status_code == 200
    assert (await db_session.execute(select(func.count()).select_from(WiRowDistanceSuggestion).where(
        WiRowDistanceSuggestion.worksheet_id == ws.id))).scalar_one() == 0


async def test_two_sessions_from_one_base_both_save_and_based_on_latest_follows_the_own_latest(client, db_session, dsx):
    """based_on_latest＝所用底版本是否為這份工時表自己的最新版；版本號在工時表內遞增，後存的成為釘版。"""
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]["version"]
    s_a = (await _open(client, ws.id)).json()["session_id"]   # 甲、乙都以第 1 版為底
    s_b = (await _open(client, ws.id)).json()["session_id"]
    dsx.zones[0]["center_cm"]["x"] = 50
    r = await _capture(client, ws.id, s_a)
    assert r.json()["based_on_latest"] is True and r.json()["detail"]["version"]["version_no"] == 2
    dsx.zones[0]["center_cm"]["x"] = 60
    r = await _capture(client, ws.id, s_b)
    assert r.status_code == 200 and r.json()["based_on_latest"] is False, "乙的底（第 1 版）已不是最新版"
    v3 = r.json()["detail"]["version"]
    assert v3["version_no"] == 3 and v3["base_version_id"] == v1["id"], "記下的底是開 session 時的第 1 版"
    assert await _pinned_id(client, ws.id) == v3["id"]
    # unchanged 分支也帶：以第 1 版為底再擷取一次相同內容（第 3 版）→ 內容相同，但底不是最新
    s_c = (await _open(client, ws.id, version=v1["id"])).json()["session_id"]
    r = await _capture(client, ws.id, s_c)
    assert r.json()["unchanged"] is True and r.json()["based_on_latest"] is False and r.json()["repinned"] is False
    s_d = (await _open(client, ws.id)).json()["session_id"]  # 底＝釘住的第 3 版＝最新
    r = await _capture(client, ws.id, s_d)
    assert r.json()["unchanged"] is True and r.json()["based_on_latest"] is True


async def test_capture_refuses_read_only_expired_and_broken_sessions_and_writes_nothing(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]["version"]
    view = (await _open(client, ws.id, mode="view", version=v1["id"])).json()["session_id"]
    r = await _capture(client, ws.id, view)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_READ_ONLY"
    r = await _capture(client, ws.id, "s-nope")
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    edit = (await _open(client, ws.id)).json()["session_id"]
    dsx.ready = False
    r = await _capture(client, ws.id, edit)
    assert r.status_code == 409 and _code(r) == "DSX_NOT_READY"
    dsx.ready = True
    dsx.layout_status = 500
    r = await _capture(client, ws.id, edit)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    dsx.layout_status = 200
    dsx.zones.append(_zone("Z-BAD", "shelf"))  # 未知類型：整份拒絕，不收一半
    r = await _capture(client, ws.id, edit)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"
    dsx.zones.pop()
    dsx.extra_scene = {"blob": "x" * (dsx_client.MAX_SCENE_BYTES + 1)}
    r = await _capture(client, ws.id, edit)
    assert r.status_code == 502, "scene 超過 1 MB 整份拒絕"
    assert await _count(db_session, sku.id) == 1, "失敗都沒有寫入"
    assert await _pinned_id(client, ws.id) == v1["id"], "失敗也不改釘版"
    assert (await _capture(client, ws.id, "bad/id")).status_code == 422


async def test_capture_on_a_frozen_worksheet_is_refused_without_calling_dsx(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    sid = (await _open(client, ws.id)).json()["session_id"]   # 草稿時開的 session
    await db_session.execute(ProcessVersion.__table__.update().where(ProcessVersion.id == ws.process_version_id)
                             .values(status="approved"))      # 之後被核准（凍結）
    await db_session.commit()
    r = await _capture(client, ws.id, sid)
    assert r.status_code == 409 and _code(r) == "CONFLICT"
    assert dsx.layout_gets == [], "不呼叫 DSX"
    assert await _count(db_session, sku.id) == 0


async def test_session_of_another_worksheet_or_another_user_cannot_be_captured_or_closed(client, db_session, dsx):
    """D5：session 要屬於這份工時表版本、且是呼叫者自己開的；對不上回 409 LAYOUT_SESSION_EXPIRED、不呼叫 DSX。"""
    sku, _ = await _sku(db_session)
    ws_a, ws_b = await _ws(db_session, sku), await _ws(db_session, sku)
    sid = (await _open(client, ws_a.id)).json()["session_id"]
    other_user = await _user(client, "approver")  # ADR-047 5b：一般 analyst 看不到別人的草稿（404），改用 approver 測 session 歸屬
    # 別份工時表（同 SKU）
    r = await _capture(client, ws_b.id, sid)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    r = await _close(client, ws_b.id, sid)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    # 別人（同一份工時表）
    r = await _capture(client, ws_a.id, sid, headers=other_user)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    r = await _close(client, ws_a.id, sid, headers=other_user)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    assert dsx.layout_gets == [] and dsx.deleted == [], "對不上就完全沒打 DSX"
    assert await _count(db_session, sku.id) == 0
    # 先核對 session 再談可否編輯：凍結的工時表拿別人的 session 也是 LAYOUT_SESSION_EXPIRED（不洩漏狀態）
    frozen = await _ws(db_session, sku, status="approved")
    r = await _capture(client, frozen.id, sid)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED"
    # 前端不能指定底：擷取只認開 session 時記下的
    r = await client.post(f"/api/v2/worksheets/{ws_a.id}/layouts/capture",
                          json={"session_id": sid, "base_version_id": str(uuid.uuid4())})
    assert r.status_code == 422
    # 本人本工時表正常
    assert (await _capture(client, ws_a.id, sid)).status_code == 200
    assert await _count_ws(db_session, ws_a) == 1 and await _count_ws(db_session, ws_b) == 0


async def test_old_sessions_without_a_worksheet_version_are_not_accepted(client, db_session, dsx):
    from ddm_v2.models.v2.layout import LayoutSession

    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    sid = (await _open(client, ws.id)).json()["session_id"]
    await db_session.execute(LayoutSession.__table__.update().where(LayoutSession.session_id == sid)
                             .values(process_version_id=None))  # 3b 之前開的舊 session
    await db_session.commit()
    r = await _capture(client, ws.id, sid)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED" and dsx.layout_gets == []


async def test_close_session_goes_to_dsx_once_and_only_for_the_right_worksheet(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    other = await _ws(db_session, sku)
    sid = (await _open(client, ws.id)).json()["session_id"]
    # 別份工時表不能關這個 session（MOST 記了它屬於哪個工時表版本），DSX 完全沒被呼叫
    r = await _close(client, other.id, sid)
    assert r.status_code == 409 and _code(r) == "LAYOUT_SESSION_EXPIRED" and dsx.deleted == []
    assert (await _close(client, ws.id, sid)).status_code == 204
    assert dsx.deleted == [sid]
    # 已關閉：MOST 不再認得，也不再打 DSX
    r = await _close(client, ws.id, sid)
    assert r.status_code == 409 and dsx.deleted == [sid]
    assert (await _close(client, ws.id, "never-opened")).status_code == 409
    assert (await _close(client, uuid.uuid4(), sid)).status_code == 404


async def test_sessions_per_user_are_capped(client, db_session, dsx, monkeypatch):
    from ddm_v2.services.v2 import layout_service

    monkeypatch.setattr(layout_service, "MAX_SESSIONS_PER_USER", 2)
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    other_user = await _user(client, "approver")  # ADR-047 5b：analyst 看不到別人的草稿，改用 approver
    assert (await _open(client, ws.id)).status_code == 200
    assert (await _open(client, ws.id)).status_code == 200
    r = await _open(client, ws.id)
    assert r.status_code == 429 and _code(r) == "RATE_LIMITED" and len(dsx.created) == 2, "超過上限就不再打 DSX"
    assert (await _open(client, ws.id, headers=other_user)).status_code == 200, "上限是每人"
    # 關掉一個就能再開
    sid = (await _open(client, ws.id, headers=other_user)).json()["session_id"]
    assert (await _close(client, ws.id, sid, headers=other_user)).status_code == 204


@pytest.mark.parametrize("sid", ["..", ".", "a/b", "a%2Fb", "-x/../y", "x" * 201])
async def test_session_ids_that_could_walk_the_dsx_path_are_rejected(client, db_session, dsx, sid):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    assert (await _capture(client, ws.id, sid)).status_code == 422
    # 有些寫法連 HTTP 客戶端都會先正規化成別的路徑；重點是不會變成 500，也沒有任何請求送到 DSX
    assert (await _close(client, ws.id, sid)).status_code < 500
    assert dsx.deleted == []


async def test_dsx_cannot_hand_back_a_path_walking_session_id(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    dsx.fixed_session_id = ".."
    r = await _open(client, ws.id)
    assert r.status_code == 502 and _code(r) == "DSX_UNREACHABLE"


# ═════════ 工時表釘版 ═════════

async def test_reading_never_pins_and_an_unpinned_worksheet_has_no_layout(client, db_session, dsx):
    """ADR-047 D6：GET 不再釘版、不回退 SKU 最新版；已釘版的工時表不受同 SKU 其他工時表擷取影響。"""
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    r = await client.get(f"/api/v2/worksheets/{ws.id}/layout")
    assert r.status_code == 200 and r.json()["layout"] is None and r.json()["is_latest"] is True
    other = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, other))["detail"]["version"]
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"] is None, "SKU 有設置，但這份工時表沒釘＝還沒有設置（不回退 SKU 最新版）"
    await db_session.refresh(ws)
    assert ws.layout_version_id is None, "GET 不寫入釘版"

    own, _ = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1))], worksheet_id=ws.id)
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"]["version"]["id"] == str(own.id) and r["is_latest"] is True and len(r["layout"]["zones"]) == 1

    dsx.zones[0]["center_cm"]["x"] = 70
    v2 = (await _capture_new(client, other.id)).json()["detail"]["version"]
    assert (await _pinned_id(client, ws.id)) == str(own.id), "別份工時表擷取新版，這份不自動變"
    # 新建的工時表沒有釘：不會自動拿到 SKU 最新版
    ws2 = await _ws(db_session, sku)
    assert (await client.get(f"/api/v2/worksheets/{ws2.id}/layout")).json()["layout"] is None
    assert v2["id"] != v1["id"]


async def test_frozen_unpinned_worksheet_has_no_layout_and_is_not_written(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    await _first_version(client, db_session, dsx, await _ws(db_session, sku))
    ws = await _ws(db_session, sku, status="approved")
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"] is None  # 以前讀得到 SKU 最新版；現在凍結且未釘版＝沒有設置
    await db_session.refresh(ws)
    assert ws.layout_version_id is None


async def test_approved_pin_does_not_change_when_others_capture(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    draft = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, draft))["detail"]["version"]
    frozen = await _ws(db_session, sku, status="approved")
    vf, _ = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1))], worksheet_id=frozen.id)
    dsx.zones[0]["center_cm"]["x"] = 71
    v2 = (await _capture_new(client, draft.id)).json()["detail"]["version"]
    assert v2["id"] != v1["id"]
    r = (await client.get(f"/api/v2/worksheets/{frozen.id}/layout")).json()
    assert r["layout"]["version"]["id"] == str(vf.id)
    await db_session.refresh(frozen)
    assert frozen.layout_version_id == vf.id


async def test_two_worksheets_of_one_sku_list_only_their_own_layouts(client, db_session, dsx):
    """GET /worksheets/{id}/layouts：依工時表版本；GET /skus/{id}/layouts 仍列整個 SKU。"""
    sku, _ = await _sku(db_session)
    ws_a, ws_b = await _ws(db_session, sku), await _ws(db_session, sku)
    la, _ = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1))], worksheet_id=ws_a.id)
    lb, _ = await make_layout(db_session, sku.id, [("B", "pick", (2, 2, 2))], worksheet_id=ws_b.id)
    orphan, _ = await make_layout(db_session, sku.id, [("C", "pick", (3, 3, 3))])
    ids = lambda r: [v["id"] for v in r.json()["versions"]]  # noqa: E731
    ra = await client.get(f"/api/v2/worksheets/{ws_a.id}/layouts")
    rb = await client.get(f"/api/v2/worksheets/{ws_b.id}/layouts")
    assert ra.status_code == 200 and ids(ra) == [str(la.id)] and ids(rb) == [str(lb.id)]
    assert ra.json()["sku_id"] == str(sku.id)
    assert {*ids(await client.get(f"/api/v2/skus/{sku.id}/layouts"))} == {str(la.id), str(lb.id), str(orphan.id)}
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/layouts")).status_code == 404
    # latest_version_id／is_latest 只看自己這份工時表版本
    wa = (await client.get(f"/api/v2/worksheets/{ws_a.id}/layout")).json()
    assert wa["latest_version_id"] == str(la.id) and wa["is_latest"] is True
    la2, _ = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1))], worksheet_id=ws_a.id, pin=False)
    wa = (await client.get(f"/api/v2/worksheets/{ws_a.id}/layout")).json()
    assert wa["latest_version_id"] == str(la2.id) and wa["is_latest"] is False
    wb = (await client.get(f"/api/v2/worksheets/{ws_b.id}/layout")).json()
    assert wb["latest_version_id"] == str(lb.id) and wb["is_latest"] is True


async def test_unpinned_worksheet_with_own_versions_reports_the_latest_but_no_layout(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v, _ = await make_layout(db_session, sku.id, [("A", "pick", (1, 1, 1))], worksheet_id=ws.id, pin=False)
    r = (await client.get(f"/api/v2/worksheets/{ws.id}/layout")).json()
    assert r["layout"] is None and r["latest_version_id"] == str(v.id) and r["is_latest"] is False


async def test_only_drafts_can_change_assignments_of_their_pinned_version(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    frozen = await _ws(db_session, sku, status="approved")
    draft = await _ws(db_session, sku)
    vf, zf = await make_layout(db_session, sku.id, [("Z1", "pick", (1, 1, 1))], worksheet_id=frozen.id)
    vd, zd = await make_layout(db_session, sku.id, [("Z1", "pick", (1, 1, 1))], worksheet_id=draft.id)
    obj = await _vocab(db_session)
    r = await client.put(f"/api/v2/worksheets/{frozen.id}/object-zones",
                         json={"items": [{"vocab_item_id": str(obj.id), "zone_id": str(zf["Z1"].id)}]})
    assert r.status_code == 409, "凍結版本不能改歸區"
    assert (await client.get(f"/api/v2/worksheets/{frozen.id}/object-zones")).status_code == 200
    r = await client.put(f"/api/v2/worksheets/{draft.id}/object-zones",
                         json={"items": [{"vocab_item_id": str(obj.id), "zone_id": str(zd["Z1"].id)}]})
    assert r.status_code == 200
    # 草稿的歸區記在草稿自己的版本，凍結那份不受影響（ADR-047：同物件在不同版本各自歸區）
    assert (await client.get(f"/api/v2/worksheets/{frozen.id}/object-zones")).json()["items"] == []
    assert vf.id != vd.id


async def test_zone_objects_names_and_nul_in_dsx_data_are_rejected_not_stored(client, db_session, dsx):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    sid = (await _open(client, ws.id)).json()["session_id"]
    dsx.zones[0]["name"] = "x" * 500
    r = await _capture(client, ws.id, sid)
    assert r.status_code == 502, "過長的名稱整份拒絕（不默默改成編號）"
    dsx.zones[0]["name"] = "拿料"
    dsx.extra_scene = {"note": "a\u0000b"}
    r = await _capture(client, ws.id, sid)
    assert r.status_code == 502, "scene 裡的 NUL 資料庫不收，先擋"
    dsx.extra_scene = {}
    dsx.zones[0]["name"] = "拿\u0000料"
    assert (await _capture(client, ws.id, sid)).status_code == 502
    assert await _count(db_session, sku.id) == 0


async def test_repin_carries_missing_assignments_clears_suggestions_and_needs_a_draft(client, db_session, dsx):
    from ddm_v2.models.v2.distance import WiRowDistanceSuggestion

    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]
    z1 = {x["dsx_zone_code"]: x["id"] for x in v1["zones"]}
    a, b = await _vocab(db_session), await _vocab(db_session, "to")
    assert (await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(a.id), "zone_id": z1["Z-PICK"]}, {"vocab_item_id": str(b.id), "zone_id": z1["Z-FIX"]}]}
    )).status_code == 200
    dsx.zones[0]["center_cm"]["x"] = 70
    v2 = (await _capture_new(client, ws.id)).json()  # 自動釘到第 2 版並補帶歸區
    assert v2["carried_assignments"] == 2 and await _pinned_id(client, ws.id) == v2["detail"]["version"]["id"]
    z2 = {x["dsx_zone_code"]: x["id"] for x in v2["detail"]["zones"]}
    # 手動改回第 1 版（工時表自己名下的）：第 2 版新增的歸區補帶回第 1 版
    c = await _vocab(db_session)
    assert (await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(c.id), "zone_id": z2["Z-FIX"]}]})).status_code == 200
    # 已存的建議：改用其他版後要清掉
    db_session.add(WiRowDistanceSuggestion(
        id=uuid.uuid4(), worksheet_id=ws.id, wi_row_id=uuid.uuid4(), slot="a0", status="unavailable",
        reason="not_assigned", endpoints={}, threshold_cm=70, person_offset_cm=[0, 0, 95], computed_by="t"))
    await db_session.commit()

    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": v1["version"]["id"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["unchanged"] is False and (out["carried_assignments"], out["dropped_assignments"]) == (1, 0)
    assert out["layout"]["layout"]["version"]["id"] == v1["version"]["id"] and out["layout"]["is_latest"] is False
    got = {i["vocab_item_id"]: i["zone_id"] for i in
           (await client.get(f"/api/v2/worksheets/{ws.id}/object-zones")).json()["items"]}
    assert got == {str(a.id): z1["Z-PICK"], str(b.id): z1["Z-FIX"], str(c.id): z1["Z-FIX"]}
    assert (await db_session.execute(select(func.count()).select_from(WiRowDistanceSuggestion).where(
        WiRowDistanceSuggestion.worksheet_id == ws.id))).scalar_one() == 0
    again = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version",
                              json={"layout_version_id": v1["version"]["id"]})
    assert again.json()["unchanged"] is True
    # 別的 SKU、同 SKU 別份工時表、沒掛工時表版本（NULL）的版本都不行（ADR-047 D1）；找不到的工時表 404
    other, _ = await _sku(db_session)
    ov = (await make_layout(db_session, other.id, [("Z", "pick", (1, 1, 1))]))[0]
    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": str(ov.id)})
    assert r.status_code == 404 and _code(r) == "LAYOUT_NOT_FOUND" and "reason" not in r.text
    sibling = await _ws(db_session, sku)
    sv = (await make_layout(db_session, sku.id, [("Z", "pick", (1, 1, 1))], worksheet_id=sibling.id))[0]
    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": str(sv.id)})
    assert r.status_code == 404 and _code(r) == "LAYOUT_NOT_FOUND" and "reason" not in r.text and str(sv.id) not in r.text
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
                                operator=(0, 0, 110), worksheet_id=ws.id)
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
                                operator=(0, 0, 110), worksheet_id=ws.id, pin=False)
    assign(db_session, v2.id, frm.id, zs2["A"].id)
    assign(db_session, v2.id, to.id, zs2["B"].id)
    await db_session.commit()
    assert await a3() == (22.4, str(v1.id))
    r = await client.post(f"/api/v2/worksheets/{ws.id}/layout-version", json={"layout_version_id": str(v2.id)})
    assert r.status_code == 200
    d, vid = await a3()
    assert vid == str(v2.id) and d == pytest.approx(((100 - 40) ** 2 + 10**2) ** 0.5, abs=0.1)


async def test_save_as_copy_gets_its_own_copy_of_the_layout_version(client, db_session, dsx):
    """ADR-047 D3（步驟 4）：另存預設沿用上一版＝複製成新工時表版本自己的一份，不再共用同一版。"""
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]["version"]
    assert await _pinned_id(client, ws.id) == v1["id"]
    dsx.zones[0]["center_cm"]["x"] = 99
    v2 = (await _capture_new(client, ws.id)).json()["detail"]["version"]  # 自動釘到第 2 版
    r = await client.post(f"/api/v2/worksheets/{ws.id}/clone")
    assert r.status_code in (200, 201), r.text
    new_id = r.json()["new_worksheet_id"]
    own = (await client.get(f"/api/v2/worksheets/{new_id}/layout")).json()["layout"]["version"]
    assert own["id"] not in (v1["id"], v2["id"]) and own["scene_bytes"] == v2["scene_bytes"]
    assert (own["version_no"], own["base_version_id"]) == (1, v2["id"])


# ═════════ 審查修正（ADR-047 步驟 3a／3b） ═════════

async def test_approval_during_the_dsx_wait_blocks_capture_and_changes_nothing(client, db_session, dsx):
    """擷取等 DSX 的期間工時表被核准：鎖內重讀版本狀態，回 409、不建版、釘版不變、距離建議不被清。"""
    from ddm_v2.models.v2.distance import WiRowDistanceSuggestion

    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]["version"]
    db_session.add(WiRowDistanceSuggestion(
        id=uuid.uuid4(), worksheet_id=ws.id, wi_row_id=uuid.uuid4(), slot="a0", status="unavailable",
        reason="not_assigned", endpoints={}, threshold_cm=70, person_offset_cm=[0, 0, 95], computed_by="t"))
    await db_session.commit()
    sid = (await _open(client, ws.id)).json()["session_id"]
    dsx.zones[0]["center_cm"]["x"] = 88

    async def approve_meanwhile() -> None:
        await db_session.execute(ProcessVersion.__table__.update().where(ProcessVersion.id == ws.process_version_id)
                                 .values(status="approved"))
        await db_session.commit()

    dsx.on_layout = approve_meanwhile
    r = await _capture(client, ws.id, sid)
    dsx.on_layout = None
    assert dsx.layout_gets[-1] == sid, "確實走到了 DSX 之後才被擋"
    assert r.status_code == 409 and _code(r) == "CONFLICT", r.text
    assert await _count_ws(db_session, ws) == 1
    assert await _pinned_id(client, ws.id) == v1["id"]
    assert (await db_session.execute(select(func.count()).select_from(WiRowDistanceSuggestion).where(
        WiRowDistanceSuggestion.worksheet_id == ws.id))).scalar_one() == 1


async def test_approval_during_the_dsx_wait_blocks_opening_an_edit_session(client, db_session, dsx, monkeypatch):
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)

    async def approve_meanwhile() -> None:
        await db_session.execute(ProcessVersion.__table__.update().where(ProcessVersion.id == ws.process_version_id)
                                 .values(status="approved"))
        await db_session.commit()

    # 在 DSX 建好 session 之後、MOST 記錄 session 之前核准
    orig = dsx_client.create_session

    async def create_then_approve(**kw):
        out = await orig(**kw)
        await approve_meanwhile()
        return out

    monkeypatch.setattr(dsx_client, "create_session", create_then_approve)
    r = await _open(client, ws.id)
    assert r.status_code == 409 and _code(r) == "CONFLICT", r.text
    assert len(dsx.deleted) == 1, "剛開的 DSX session 被關掉"
    from ddm_v2.models.v2.layout import LayoutSession

    assert (await db_session.execute(select(func.count()).select_from(LayoutSession).where(
        LayoutSession.process_version_id == ws.process_version_id))).scalar_one() == 0


async def test_cloned_draft_has_its_own_copy_and_can_open_view_capture_and_pin_its_own(client, db_session, dsx):
    """clone（預設 carry）後新草稿釘在自己的複本：預設底與 view 要能還原，擷取接在複本之後（第 2 版）。"""
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]
    a = await _vocab(db_session)
    z1 = {x["dsx_zone_code"]: x["id"] for x in v1["zones"]}
    assert (await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(a.id), "zone_id": z1["Z-PICK"]}]})).status_code == 200
    r = await client.post(f"/api/v2/worksheets/{ws.id}/clone")
    assert r.status_code in (200, 201), r.text
    new_id = uuid.UUID(r.json()["new_worksheet_id"])
    pinned = await _pinned_id(client, new_id)
    assert pinned not in (None, v1["version"]["id"])
    listed = (await client.get(f"/api/v2/worksheets/{new_id}/layouts")).json()["versions"]
    assert [v["id"] for v in listed] == [pinned], "清單只列自己的版本（就是這份複本）"
    # 預設底＝自己的複本
    r = await _open(client, new_id)
    assert r.status_code == 200 and r.json()["base_version_id"] == pinned, r.text
    sent = dsx.created[-1]["base"]
    assert sent["type"] == "scene" and sent["scene"]["zones"] == ["Z-PICK", "Z-FIX"]
    # view 還原釘的版本；明確指定別份工時表的別版仍是 404
    r = await _open(client, new_id, mode="view", version=pinned)
    assert r.status_code == 200 and dsx.created[-1]["mode"] == "view"
    other = await _ws(db_session, sku)
    foreign = (await make_layout(db_session, sku.id, [("Z", "pick", (1, 1, 1))], worksheet_id=other.id))[0]
    assert (await _open(client, new_id, version=foreign.id)).status_code == 404
    # 來源（clone 前）的版本也不是這份的：404
    assert (await _open(client, new_id, version=v1["version"]["id"])).status_code == 404
    # 改釘到已釘的同一版：unchanged
    r = await client.post(f"/api/v2/worksheets/{new_id}/layout-version", json={"layout_version_id": pinned})
    assert r.status_code == 200 and r.json()["unchanged"] is True
    # 擷取：接在自己的複本之後成第 2 版，釘到它，歸區沿用
    dsx.zones[0]["center_cm"]["x"] = 71
    sid = (await _open(client, new_id)).json()["session_id"]
    r = await _capture(client, new_id, sid)
    assert r.status_code == 200, r.text
    out = r.json()
    new_pv = (await db_session.execute(select(MostWorksheet.process_version_id).where(MostWorksheet.id == new_id))).scalar_one()
    assert out["detail"]["version"]["process_version_id"] == str(new_pv) != str(ws.process_version_id)
    assert out["detail"]["version"]["version_no"] == 2 and out["based_on_latest"] is True
    assert out["detail"]["version"]["base_version_id"] == pinned
    assert (out["carried_assignments"], out["dropped_assignments"]) == (1, 0)
    assert await _pinned_id(client, new_id) == out["detail"]["version"]["id"]


async def test_pinned_layout_with_null_worksheet_version_is_still_the_default_base(client, db_session, dsx):
    """已釘版但該版 process_version_id 為 NULL（孤兒）的工時表：預設底與 view 可用；指定其他孤兒版本仍是 404。"""
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    orphan = (await make_layout(db_session, sku.id, [("Z-PICK", "pick", (1, 1, 1)), ("Z-FIX", "fixture", (2, 2, 2))]))[0]
    await db_session.execute(MostWorksheet.__table__.update().where(MostWorksheet.id == ws.id)
                             .values(layout_version_id=orphan.id))
    await db_session.commit()
    r = await _open(client, ws.id)
    assert r.status_code == 200 and r.json()["base_version_id"] == str(orphan.id), r.text
    assert (await _open(client, ws.id, mode="view", version=orphan.id)).status_code == 200
    stranger = (await make_layout(db_session, sku.id, [("Z", "pick", (1, 1, 1))]))[0]
    assert (await _open(client, ws.id, version=stranger.id)).status_code == 404


async def test_capture_counts_are_the_first_carry_only_not_the_sum(client, db_session, dsx):
    """最新版與釘版不同時，補帶的結果不再加到第一次的計數上。"""
    sku, _ = await _sku(db_session)
    ws = await _ws(db_session, sku)
    v1 = (await _first_version(client, db_session, dsx, ws))["detail"]
    z1 = {x["dsx_zone_code"]: x["id"] for x in v1["zones"]}
    a, b = await _vocab(db_session), await _vocab(db_session, "to")
    assert (await client.put(f"/api/v2/worksheets/{ws.id}/object-zones", json={"items": [
        {"vocab_item_id": str(a.id), "zone_id": z1["Z-PICK"]}, {"vocab_item_id": str(b.id), "zone_id": z1["Z-FIX"]}]})
            ).status_code == 200
    dsx.zones[0]["center_cm"]["x"] = 45
    out2 = (await _capture_new(client, ws.id)).json()  # 第 2 版，歸區帶過去（2, 0）
    assert (out2["carried_assignments"], out2["dropped_assignments"]) == (2, 0)
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/layout-version",
                              json={"layout_version_id": v1["version"]["id"]})).status_code == 200  # 改釘回第 1 版（最新是第 2 版）
    del dsx.zones[1]  # 治具區不見了
    out3 = (await _capture_new(client, ws.id)).json()
    assert out3["detail"]["version"]["version_no"] == 3
    assert (out3["carried_assignments"], out3["dropped_assignments"]) == (1, 1), "第一次從最新版帶入的數字；補帶不相加"
