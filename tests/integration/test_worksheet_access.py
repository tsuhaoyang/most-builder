"""ADR-047 步驟 5b：工時表擁有者與可見範圍（整合）。

「每個端點」的清單由路由表產生（`iter_mounted_api_routes`），不是手寫：新增帶工時表路徑參數的端點
會自動進這支測試。規則見 `ddm_v2/auth/worksheet_access.py`。
"""
from __future__ import annotations

import re
import uuid

import pytest
from _ownership import set_owner

from ddm_v2.api.route_registry import iter_mounted_api_routes
from ddm_v2.main import create_app

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("owner_backfill")]

GM_CYCLE = {"seq": "GM", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 25},
            "p5": {"p_base_code": "p_place_none"}}
PARAM_FOR = {"worksheet_id": "ws", "wi_row_id": "row", "draft_id": "draft", "import_id": "imp", "run_id": "run"}


async def _user(client, role: str | None, tag: str) -> dict:
    emp = f"UT_ACC_{tag}_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users", json={"employee_no": emp, "display_name": emp,
                                                       "roles": [role] if role else []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


def _emp(h: dict) -> str:
    return h["X-Username"]


class World:
    """A 的草稿工時表與周邊（列、草稿列、匯入、AI 解析紀錄）＋ B（另一位 analyst）、approver、viewer。"""


@pytest.fixture
async def w(client, db_session) -> World:
    from ddm_v2.models.v2.import_staging import ExcelImport
    from ddm_v2.models.v2.worksheet import WiRow

    x = World()
    x.a, x.b = await _user(client, "analyst", "A"), await _user(client, "analyst", "B")
    x.ap, x.v = await _user(client, "approver", "AP"), await _user(client, None, "V")
    site = (await client.get("/api/v2/sites")).json()
    if not site:
        pytest.skip("無 site（先跑 dev_seed_v2.py）")
    sfx = uuid.uuid4().hex[:8]
    pid = (await client.post("/api/v2/products", json={"site_id": site[0]["id"], "name_zh": "ACC", "external_code": f"ACC-{sfx}"})).json()["id"]
    x.sku = (await client.post("/api/v2/skus", json={"product_id": pid, "sku_code": f"ACC-{sfx}", "name_zh": "ACC"})).json()["id"]
    r = await client.post(f"/api/v2/skus/{x.sku}/worksheets", json={"model_label": "ACC", "analyst": "A"}, headers=x.a)
    assert r.status_code == 201, r.text
    x.ws = r.json()["worksheet_id"]
    row = WiRow(worksheet_id=uuid.UUID(x.ws), seq_no=1)
    db_session.add(row)
    imp = ExcelImport(id=uuid.uuid4(), worksheet_id=uuid.UUID(x.ws), status="uploaded", raw_payload={"sheets": []},
                      imported_by=_emp(x.a))
    db_session.add(imp)
    await db_session.commit()
    x.row, x.imp = str(row.id), str(imp.id)
    r = await client.post(f"/api/v2/worksheets/{x.ws}/drafts", headers=x.a, json={"items": [{"content": {
        "hand": "RH", "frequency": 1, "narrative": "acc", "cycle": GM_CYCLE, "distance_status": "not_applicable"}}]})
    assert r.status_code == 201, r.text
    x.draft = r.json()["items"][0]["id"]
    rs = (await client.get("/api/v2/rule-sets")).json()
    r = await client.post("/api/v2/worksheets/nl-draft", headers=x.a,
                          json={"text": f"拿起DIMM{uuid.uuid4().hex[:5]}", "rule_set_code": rs[0]["code"], "worksheet_id": x.ws})
    assert r.status_code == 200, r.text
    x.run = r.json()["ai"]["run_id"]
    return x


def _url(path: str, w: World) -> str:
    def fill(m):
        name = m.group(1)
        if name in PARAM_FOR:
            return getattr(w, PARAM_FOR[name])
        return "0" if name == "row_index" else str(uuid.uuid4())
    return re.sub(r"\{(\w+)[^}]*\}", fill, path)


def _guarded_routes():
    out = [(m, r.path) for r in iter_mounted_api_routes(create_app()) for m in sorted(r.methods)
           if any(p in PARAM_FOR for p in re.findall(r"\{(\w+)", r.path))]
    assert len(out) >= 60, "路由表走訪退化"
    return out


async def _call(client, method, path, w, headers):
    kw = {} if method in ("GET", "HEAD") else {"json": {}}
    return await client.request(method, _url(path, w), headers=headers, **kw)


async def _publish(client, w, who):
    """核准前要有符合目前 revision 的 Level 驗證；驗證與核准都由 who（approver／admin）做。"""
    v = await client.post(f"/api/v2/worksheets/{w.ws}/level/validate", headers=who)
    assert v.status_code == 200, v.text
    return await client.post(f"/api/v2/worksheets/{w.ws}/publish", headers=who)


@pytest.mark.parametrize("who", ["b", "v"])  # b＝非擁有者 analyst；v＝viewer（2026-12-29 Q2 改判：同 analyst）
async def test_non_owner_gets_404_on_every_guarded_endpoint(client, w, who):
    """B／viewer 對 A 的草稿工時表（及其列、草稿、匯入、解析紀錄）逐一呼叫每個端點：全部 404、錯誤信封一致。"""
    bad, shapes = [], set()
    routes = _guarded_routes()
    for method, path in routes:
        r = await _call(client, method, path, w, getattr(w, who))
        if r.status_code != 404:
            bad.append(f"{method} {path} -> {r.status_code}")
            continue
        e = r.json()["error"]
        shapes.add((e["code"], e["detail"]["code"]))
    assert not bad, "\n".join(bad)
    assert shapes == {("NOT_FOUND", "NOT_FOUND")}
    assert len(routes) >= 64


async def test_unauthorized_404_is_indistinguishable_from_nonexistent(client, w):
    """同一個端點：對 A 的草稿（B 呼叫）與對不存在的 id，回應只差 id 本身。"""
    ghost = str(uuid.uuid4())
    for path, real, attr in [("/api/v2/worksheets/{worksheet_id}", w.ws, "worksheet_id"),
                             ("/api/v2/worksheets/{worksheet_id}/precedence", w.ws, "worksheet_id"),
                             ("/api/v2/wi-rows/{wi_row_id}/context", w.row, "wi_row_id"),
                             ("/api/v2/imports/{import_id}", w.imp, "import_id"),
                             ("/api/v2/nl-drafts/{run_id}/reviews", w.run, "run_id")]:
        denied = await client.get(path.replace("{" + attr + "}", real), headers=w.b)
        missing = await client.get(path.replace("{" + attr + "}", ghost), headers=w.b)
        assert denied.status_code == missing.status_code == 404
        assert denied.text.replace(real, "X") == missing.text.replace(ghost, "X"), path


async def test_owner_approver_admin_can_read_and_approver_can_publish(client, w):
    for h in (w.a, w.ap, {}):  # {} ＝ client 預設的 admin
        assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=h)).status_code == 200
        assert (await client.get(f"/api/v2/worksheets/{w.ws}/versions", headers=h)).status_code == 200
        assert (await client.get(f"/api/v2/worksheets/{w.ws}/export/wi-preview", headers=h)).status_code == 200
    r = await _publish(client, w, w.ap)
    assert r.status_code == 200, r.text


async def test_admin_can_publish_other_users_draft(client, w):
    r = await _publish(client, w, {})
    assert r.status_code == 200, r.text


async def test_viewer_cannot_read_others_drafts(client, w):
    """viewer 對別人的草稿：讀 404；寫入也被守門先擋成 404（守門先於角色門檻）。"""
    for path in ("", "/precedence", "/versions", "/export/wi-preview"):
        assert (await client.get(f"/api/v2/worksheets/{w.ws}{path}", headers=w.v)).status_code == 404, path
    for method, path in [("PUT", "/worksheets/{ws}"), ("POST", "/worksheets/{ws}/clone"),
                         ("POST", "/worksheets/{ws}/publish")]:
        r = await client.request(method, f"/api/v2{path.format(ws=w.ws)}", headers=w.v, json={})
        assert r.status_code == 404, f"{method} {path} -> {r.status_code}"


async def test_approved_version_is_readable_and_clonable_by_everyone(client, w):
    assert (await _publish(client, w, w.ap)).status_code == 200
    for h in (w.b, w.v):
        assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=h)).status_code == 200
        assert (await client.get(f"/api/v2/worksheets/{w.ws}/export/wi-preview", headers=h)).status_code == 200
    # 寫入仍照凍結規則：B 看得到、但不能改（409，不是 404）
    r = await client.put(f"/api/v2/worksheets/{w.ws}", headers=w.b, json={"rows": []})
    assert r.status_code in (409, 422), r.text
    assert r.status_code != 404
    # 另存新版：B 可 clone，新版擁有者是 B
    c = await client.post(f"/api/v2/worksheets/{w.ws}/clone", headers=w.b)
    assert c.status_code == 200, c.text
    new = c.json()["new_worksheet_id"]
    mine = (await client.get(f"/api/v2/skus/{w.sku}/worksheets", headers=w.b)).json()
    assert {x["worksheet_id"]: x["owner_employee_no"] for x in mine}[new] == _emp(w.b)
    assert (await client.get(f"/api/v2/worksheets/{new}", headers=w.b)).status_code == 200
    assert (await client.get(f"/api/v2/worksheets/{new}", headers=w.a)).status_code == 404, "B 的新草稿，A 看不到"


async def test_null_owner_draft_is_only_for_approver_and_admin(client, db_session, w):
    await set_owner(db_session, w.ws, None)
    for h in (w.a, w.b, w.v):
        assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=h)).status_code == 404
    for h in (w.ap, {}):
        assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=h)).status_code == 200
    assert (await _publish(client, w, w.ap)).status_code == 200
    for h in (w.a, w.b, w.v):  # 核准後人人可讀
        assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=h)).status_code == 200


async def test_listing_is_filtered_not_forbidden(client, db_session, w):
    r_b = await client.post(f"/api/v2/skus/{w.sku}/worksheets", json={"model_label": "B", "analyst": "B"}, headers=w.b)
    assert r_b.status_code == 201
    b_ws = r_b.json()["worksheet_id"]

    async def ids(h):
        r = await client.get(f"/api/v2/skus/{w.sku}/worksheets", headers=h)
        assert r.status_code == 200
        return {x["worksheet_id"]: x for x in r.json()}

    assert set(await ids(w.a)) == {w.ws}
    assert set(await ids(w.b)) == {b_ws}
    assert set(await ids(w.v)) == set()  # viewer 列表不含別人的草稿（Q2 改判）
    listed = await ids(w.ap)
    assert set(listed) == {w.ws, b_ws} and listed[w.ws]["owner_employee_no"] == _emp(w.a)
    assert set(await ids({})) == {w.ws, b_ws}
    # 已核准的人人看得到
    assert (await _publish(client, w, w.ap)).status_code == 200
    assert set(await ids(w.b)) == {w.ws, b_ws}
    assert set(await ids(w.v)) == {w.ws}  # viewer：已核准的仍可讀，B 的草稿仍看不到
    # NULL 擁有者的草稿：只有 approver／admin 的清單看得到
    await set_owner(db_session, b_ws, None)
    assert set(await ids(w.b)) == {w.ws}
    assert set(await ids(w.ap)) == {w.ws, b_ws}


async def test_versions_list_and_cases_do_not_leak_other_users_drafts(client, w):
    assert (await _publish(client, w, w.ap)).status_code == 200
    c = await client.post(f"/api/v2/worksheets/{w.ws}/clone", headers=w.a)  # A 的第二版（草稿）
    a_draft = c.json()["new_worksheet_id"]
    vers = (await client.get(f"/api/v2/worksheets/{w.ws}/versions", headers=w.b)).json()["versions"]
    assert {v["worksheet_id"] for v in vers} == {w.ws}, "B 的版本清單不含 A 的草稿"
    vers_a = (await client.get(f"/api/v2/worksheets/{w.ws}/versions", headers=w.a)).json()["versions"]
    assert {v["worksheet_id"] for v in vers_a} == {w.ws, a_draft}

    async def case_ws(h):
        items = (await client.get("/api/v2/cases?limit=200", headers=h)).json()["items"]
        return {v["worksheet_id"] for i in items if i["sku_id"] == w.sku for v in i["versions"]}

    assert await case_ws(w.b) == {w.ws}
    assert await case_ws(w.v) == {w.ws}  # viewer 同 B：列表不含 A 的草稿
    assert await case_ws(w.a) == {w.ws, a_draft}
    assert await case_ws(w.ap) == {w.ws, a_draft}


async def test_clone_owner_is_the_actor_and_create_owner_is_the_creator(client, w):
    listed = {x["worksheet_id"]: x for x in (await client.get(f"/api/v2/skus/{w.sku}/worksheets", headers=w.a)).json()}
    assert listed[w.ws]["owner_employee_no"] == _emp(w.a)
    c = await client.post(f"/api/v2/worksheets/{w.ws}/clone", headers=w.ap)  # approver 另存 A 的草稿
    assert c.status_code == 200, c.text
    listed = {x["worksheet_id"]: x for x in (await client.get(f"/api/v2/skus/{w.sku}/worksheets", headers=w.ap)).json()}
    assert listed[c.json()["new_worksheet_id"]]["owner_employee_no"] == _emp(w.ap)


async def test_inline_guarded_endpoints_for_non_owner(client, db_session, w):
    """路徑沒帶工時表、但 body／query 指向它的端點（INLINE_GUARDED）：B 一律 404。"""
    from ddm_v2.models.v2.import_staging import ExcelImport

    mine = ExcelImport(id=uuid.uuid4(), status="mapped", raw_payload={"sheets": []}, imported_by=_emp(w.b),
                       staged_rows=[{"_row": 1, "description": "x"}], column_map={"description": 0})
    db_session.add(mine)
    await db_session.commit()
    xlsx = _tiny_xlsx()
    r = await client.post(f"/api/v2/imports/upload?worksheet_id={w.ws}", headers=w.b,
                          files={"file": ("t.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 404, r.text
    r = await client.post(f"/api/v2/imports/{mine.id}/submit", headers=w.b, json={"worksheet_id": w.ws})
    assert r.status_code == 404, r.text
    rs = (await client.get("/api/v2/rule-sets")).json()[0]["code"]
    r = await client.post("/api/v2/worksheets/nl-draft", headers=w.b,
                          json={"text": "拿起DIMM", "rule_set_code": rs, "worksheet_id": w.ws})
    assert r.status_code == 404, r.text
    r = await client.post("/api/v2/dsx/a3-distance", headers=w.b,
                          json={"wi_row_id": w.row, "from_vocab_id": str(uuid.uuid4()), "to_vocab_id": str(uuid.uuid4())})
    assert r.status_code == 404, r.text
    # 還有 A 自己的匯入，B 摸不到；upload 綁 A 的工時表，A 本人可以
    assert (await client.get(f"/api/v2/imports/{w.imp}", headers=w.b)).status_code == 404
    r = await client.post(f"/api/v2/imports/upload?worksheet_id={w.ws}", headers=w.a,
                          files={"file": ("t.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text


def _tiny_xlsx() -> bytes:
    import io

    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.append(["desc"])
    wb.active.append(["拿起零件"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def test_assign_owner_script_moves_access_and_validates_the_owner(client, db_session, w):
    import importlib.util
    import pathlib
    import sys

    p = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "assign_worksheet_owner.py"
    spec = importlib.util.spec_from_file_location("_assign_owner", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    ws = uuid.UUID(w.ws)
    assert await mod.assign(db_session, ws, "NOBODY_" + uuid.uuid4().hex[:6]) == 2, "員編不存在"
    assert await mod.assign(db_session, uuid.uuid4(), _emp(w.b)) == 2, "工時表不存在"
    assert await mod.assign(db_session, ws, _emp(w.v)) == 2, "viewer 不能當擁有者（至少 analyst）"
    assert await mod.assign(db_session, ws, _emp(w.b)) == 0
    await db_session.commit()
    assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=w.b)).status_code == 200
    assert (await client.get(f"/api/v2/worksheets/{w.ws}", headers=w.a)).status_code == 404
    assert await mod.assign(db_session, ws, _emp(w.b)) == 0, "冪等"


# ── S1：編輯區草稿不隨核准公開 ─────────────────────────────────────────────────────

def _draft_ids(body: dict) -> list[str]:
    return [x["id"] for x in body["items"] if x.get("kind") == "draft"]


async def test_unconfirmed_drafts_stay_private_after_approval(client, w):
    """A 建草稿列、approver 核准後：B（analyst）讀不到草稿本身，仍能讀工時表與 clone；A、approver、admin 讀得到。"""
    assert (await _publish(client, w, w.ap)).status_code == 200
    ws = f"/api/v2/worksheets/{w.ws}"

    for h in (w.a, w.ap, {}):
        lst = (await client.get(f"{ws}/drafts", headers=h)).json()
        assert [d["id"] for d in lst["items"]] == [w.draft]
        wr = (await client.get(f"{ws}/work-rows", headers=h)).json()
        assert _draft_ids(wr) == [w.draft] and wr["summary"]["unconfirmed"] == 1
        assert (await client.get(f"{ws}/rows/{w.draft}/events", headers=h)).status_code == 200
        assert (await client.get(f"{ws}/drafts/objects", headers=h)).status_code == 200

    # B：草稿清單與物件清單是空的，work-rows 只有已寫入的列（summary 一併調整），草稿的處理紀錄與修改都是 404
    assert (await client.get(f"{ws}/drafts", headers=w.b)).json()["items"] == []
    objs = (await client.get(f"{ws}/drafts/objects", headers=w.b))
    assert objs.status_code == 200 and objs.json()["objects"] == [] and objs.json()["drafts_without_object"] == 0
    wr = (await client.get(f"{ws}/work-rows", headers=w.b)).json()
    assert _draft_ids(wr) == [] and all(x["kind"] == "row" for x in wr["items"])
    assert wr["summary"]["unconfirmed"] == 0 and wr["summary"]["pending"] == 0 and wr["summary"]["blocked_rows"] == 0
    assert wr["summary"]["written"] == len(wr["items"])
    assert (await client.get(f"{ws}/rows/{w.draft}/events", headers=w.b)).status_code == 404
    assert (await client.patch(f"/api/v2/worksheet-drafts/{w.draft}", headers=w.b, json={})).status_code == 404
    assert (await client.delete(f"/api/v2/worksheet-drafts/{w.draft}", headers=w.b)).status_code == 404
    # 已寫入的列的處理紀錄與工時表本身、clone 不受影響
    assert (await client.get(f"{ws}/rows/{w.row}/events", headers=w.b)).status_code == 200
    assert (await client.get(ws, headers=w.b)).status_code == 200
    assert (await client.get(f"{ws}/candidate-vocab", headers=w.b)).status_code == 200
    assert (await client.post(f"{ws}/clone", headers=w.b)).status_code == 200
    # 草稿沒被 B 的請求動到
    assert (await client.get(f"{ws}/drafts", headers=w.a)).json()["items"][0]["id"] == w.draft


@pytest.mark.parametrize("path,body", [("dismiss-hint", {"code": "multi_pickup"}),
                                       ("adopt-object-count", {"expected_row_ids": [str(uuid.uuid4())]})])
async def test_hint_status_codes_for_people_without_draft_access(client, w, path, body):
    """「略過」與「採用」：草稿工時表對非擁有者 analyst 與 viewer 是 404；核准後看得到正本，analyst 得 409（凍結）、viewer 得 403，
    而且都看不出草稿列存不存在。"""
    def url(row): return f"/api/v2/worksheets/{w.ws}/rows/{row}/{path}"
    ghost = uuid.uuid4()
    for h in (w.b, w.v):
        r = await client.post(url(w.draft), headers=h, json=body)
        assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND", r.text
    assert (await _publish(client, w, w.ap)).status_code == 200
    for h, status in ((w.b, 409), (w.v, 403)):
        r, g = [await client.post(url(x), headers=h, json=body) for x in (w.draft, ghost)]
        assert r.status_code == g.status_code == status and g.json() == r.json(), r.text
        assert h is w.v or r.json()["error"]["code"] == "CONFLICT", r.text
    left = (await client.get(f"/api/v2/worksheets/{w.ws}/drafts", headers=w.a)).json()["items"]
    assert [d["id"] for d in left] == [w.draft] and "dismissed" not in (left[0]["parse_snapshot"] or {})


async def test_ai_review_count_is_private_after_approval(client, db_session, w):
    """草稿帶一個 AI 提示、沒有擋下問題：有權者的 `review_rows` 是 1，B（analyst）是 0，`by_code` 也看不到提示代碼。"""
    from ddm_v2.models.v2.wi_draft import WiDraftRow

    d = await db_session.get(WiDraftRow, uuid.UUID(w.draft))
    d.content = {**d.content, "distance_status": "manual"}  # 原本缺「到哪裡」會擋下，改成手填距離，只留提示
    d.parse_snapshot = {"complete": True, "issues": ["ai_possible_duplicate"]}
    await db_session.commit()
    assert (await _publish(client, w, w.ap)).status_code == 200

    async def summary(h) -> dict:
        r = await client.get(f"/api/v2/worksheets/{w.ws}/work-rows", headers=h)
        assert r.status_code == 200, r.text
        return r.json()["summary"]

    for h in (w.a, w.ap, {}):
        s = await summary(h)
        assert (s["blocked_rows"], s["review_rows"], s["by_code"].get("ai_possible_duplicate")) == (0, 1, 1)
    s = await summary(w.b)
    assert s["review_rows"] == 0 and "ai_possible_duplicate" not in s["by_code"]


async def test_open_draft_count_in_case_list_is_private(client, w):
    assert (await _publish(client, w, w.ap)).status_code == 200

    async def open_drafts(h) -> int:
        r = await client.get("/api/v2/cases", params={"limit": 200}, headers=h)
        assert r.status_code == 200, r.text
        return next(c["open_draft_count"] for c in r.json()["items"] if c["worksheet_id"] == w.ws)

    assert await open_drafts(w.a) == 1
    assert await open_drafts(w.ap) == 1
    assert await open_drafts(w.b) == 0


# ── S2：設置版本照所屬工時表過濾 ──────────────────────────────────────────────────

async def test_layout_versions_follow_their_worksheet_visibility(client, db_session, w):
    from _layout_builders import make_layout

    sku = uuid.UUID(w.sku)
    mine, _ = await make_layout(db_session, sku, [("A-PICK", "pick", (1, 1, 1))], worksheet_id=uuid.UUID(w.ws))
    orphan, _ = await make_layout(db_session, sku, [("O-PICK", "pick", (2, 2, 2))])
    lid, oid = str(mine.id), str(orphan.id)

    async def listed(h):
        r = await client.get(f"/api/v2/skus/{w.sku}/layouts", headers=h)
        assert r.status_code == 200, r.text
        return {x["id"] for x in r.json()["versions"]}

    # A 的草稿工時表：B 看不到它的設置（明細 404、SKU 清單不列），孤兒公開
    assert (await client.get(f"/api/v2/layouts/{lid}", headers=w.b)).status_code == 404
    assert (await client.get(f"/api/v2/layouts/{oid}", headers=w.b)).status_code == 200
    assert await listed(w.b) == {oid}
    for h in (w.a, w.ap, {}):  # 擁有者、approver、admin
        assert (await client.get(f"/api/v2/layouts/{lid}", headers=h)).status_code == 200
        assert await listed(h) == {lid, oid}
    assert (await client.get(f"/api/v2/layouts/{lid}", headers=w.v)).status_code == 404  # viewer 同 B（Q2 改判）
    assert await listed(w.v) == {oid}
    # 不存在與無權同一個錯誤
    ghost = await client.get(f"/api/v2/layouts/{uuid.uuid4()}", headers=w.b)
    denied = await client.get(f"/api/v2/layouts/{lid}", headers=w.b)
    assert ghost.status_code == denied.status_code == 404 and ghost.json() == denied.json()
    # 核准後人人可讀
    assert (await _publish(client, w, w.ap)).status_code == 200
    assert (await client.get(f"/api/v2/layouts/{lid}", headers=w.b)).status_code == 200
    assert await listed(w.b) == {lid, oid}


# ── 5g：沒綁工時表也沒綁匯入的解析紀錄只有建立者與 approver／admin ───────────────────

async def test_unbound_parse_run_is_private_to_creator(client, w):
    rs = (await client.get("/api/v2/rule-sets")).json()
    r = await client.post("/api/v2/worksheets/nl-draft", headers=w.a,
                          json={"text": f"拿起DIMM{uuid.uuid4().hex[:5]}", "rule_set_code": rs[0]["code"]})
    assert r.status_code == 200, r.text
    run = r.json()["ai"]["run_id"]
    url = f"/api/v2/nl-drafts/{run}/reviews"
    for h in (w.a, w.ap, {}):
        assert (await client.get(url, headers=h)).status_code == 200
    for h in (w.b, w.v):
        assert (await client.get(url, headers=h)).status_code == 404


async def test_blank_drafts_refuse_other_peoples_import_rows(client, db_session, w):
    """5g：add_blank_import_drafts 同樣照匯入批次的可見性（上傳者或 approver／admin），別人的批次視同不存在。"""
    from ddm_v2.models.v2.import_staging import ImportRow

    row = ImportRow(id=uuid.uuid4(), import_id=uuid.UUID(w.imp), source_row_no=2,
                    normalized_data={"description": "拿起螺絲"}, input_hash="h")
    db_session.add(row)
    await set_owner(db_session, w.ws, _emp(w.b))  # B 擁有工時表（看得到），但匯入批次是 A 上傳的
    await db_session.commit()
    url = f"/api/v2/worksheets/{w.ws}/drafts/blank-from-import"
    r = await client.post(url, headers=w.b, json={"import_row_ids": [str(row.id)]})
    assert r.status_code == 404 and r.json()["error"]["detail"]["resource"] == "import_row", r.text
    r = await client.post(url, headers=w.ap, json={"import_row_ids": [str(row.id)]})
    assert r.status_code == 201, r.text
