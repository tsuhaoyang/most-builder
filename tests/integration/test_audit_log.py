"""稽核日誌 API 整合測試（impl-06c）。

涵蓋：
- RBAC：analyst 以下無法查詢（403）
- 正常查詢：publish worksheet 後 audit-log 至少有一筆 action='approve'
- 過濾：?entity_type=process_version 只回 process_version 筆
"""
from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.integration

# 固定的 demo worksheet id（與 test_worksheet.py 相同；需先跑 dev_seed_v2.py）
WS = "55555555-5555-5555-5555-555555555555"


async def _seeded(client) -> bool:
    return (await client.get(f"/api/v2/worksheets/{WS}")).status_code == 200


# ── RBAC 守門 ────────────────────────────────────────────────────────

async def test_list_requires_approver(client):
    """analyst（或更低）查 audit-log → 403。

    以 IEC141289 admin 建立一個 analyst 使用者，再用該使用者的 X-Username 存取。
    """
    analyst_emp = f"UT_AUDIT_ANALYST_{uuid.uuid4().hex[:6]}"

    # 先用 admin 建立 analyst 使用者
    r = await client.post(
        "/api/v2/admin/users",
        json={"employee_no": analyst_emp, "display_name": "UT Analyst", "roles": ["analyst"]},
    )
    assert r.status_code == 200, f"建立 analyst 使用者失敗：{r.text}"

    # analyst 查 audit-log → 403
    r = await client.get("/api/v2/audit-log", headers={"X-Username": analyst_emp})
    assert r.status_code == 403, f"預期 403，得到 {r.status_code}：{r.text}"


# ── 正常查詢 ─────────────────────────────────────────────────────────

async def test_list_returns_entries(client):
    """publish 一個 worksheet → audit-log 至少有一筆 action='approve'。

    IEC141289 為 admin（approver 以上），可查詢 audit-log。
    """
    if not await _seeded(client):
        pytest.skip("demo worksheet 未種（先跑 dev_seed_v2.py）")

    # clone 一個 draft 以確保有 draft 可 publish（不動原始 demo 狀態）
    clone_r = await client.post(f"/api/v2/worksheets/{WS}/clone")
    assert clone_r.status_code == 200, f"clone 失敗：{clone_r.text}"
    new_ws_id = clone_r.json()["new_worksheet_id"]

    # publish → 觸發 log_audit(action='approve', entity_type='process_version')
    pub_r = await client.post(f"/api/v2/worksheets/{new_ws_id}/publish")
    assert pub_r.status_code == 200, f"publish 失敗：{pub_r.text}"

    # 查 audit-log（admin 身分，有 approver 以上）
    r = await client.get("/api/v2/audit-log")
    assert r.status_code == 200, f"GET audit-log 失敗：{r.text}"
    body = r.json()
    assert "total" in body and "items" in body
    assert body["total"] >= 1

    # 至少有一筆 action='approve'
    actions = {item["action"] for item in body["items"]}
    assert "approve" in actions, f"items 中找不到 action='approve'：{actions}"


# ── entity_type 過濾 ──────────────────────────────────────────────────

async def test_list_filter_entity_type(client):
    """?entity_type=process_version 只回 process_version 筆，其他 entity_type 不出現。"""
    if not await _seeded(client):
        pytest.skip("demo worksheet 未種（先跑 dev_seed_v2.py）")

    # 確保 audit-log 中有 process_version 紀錄（publish 一次）
    clone_r = await client.post(f"/api/v2/worksheets/{WS}/clone")
    assert clone_r.status_code == 200, clone_r.text
    new_ws_id = clone_r.json()["new_worksheet_id"]
    await client.post(f"/api/v2/worksheets/{new_ws_id}/publish")

    # 過濾 entity_type=process_version
    r = await client.get("/api/v2/audit-log", params={"entity_type": "process_version"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] >= 1
    for item in body["items"]:
        assert item["entity_type"] == "process_version", (
            f"過濾後不應出現 entity_type={item['entity_type']}"
        )

    # 反向驗證：entity_type=motion_module 結果只含 motion_module（即使有其他類型資料）
    r2 = await client.get("/api/v2/audit-log", params={"entity_type": "motion_module"})
    assert r2.status_code == 200, r2.text
    for item in r2.json()["items"]:
        assert item["entity_type"] == "motion_module"


# ── site_id 過濾 ──────────────────────────────────────────────────────

async def test_list_filter_site_id(client):
    """?site_id=<不存在的 UUID> → 200 且 process_version 筆為 0。

    使用不存在的 site_id（全零 UUID 末三位 099）過濾，
    期望 process_version 類型的紀錄全被過濾掉（0 筆），
    但 API 仍回傳 200 OK（非 404）。
    """
    NONEXISTENT_SITE = "00000000-0000-0000-0000-000000000099"

    r = await client.get("/api/v2/audit-log", params={"site_id": NONEXISTENT_SITE})
    assert r.status_code == 200, f"預期 200，得到 {r.status_code}：{r.text}"
    body = r.json()
    assert "total" in body and "items" in body

    # process_version 類型必須全被過濾掉
    pv_items = [item for item in body["items"] if item["entity_type"] == "process_version"]
    assert len(pv_items) == 0, (
        f"不存在的 site_id 應過濾掉所有 process_version，但仍有 {len(pv_items)} 筆：{pv_items}"
    )


# ── exclude_action 過濾 ───────────────────────────────────────────────

async def test_list_exclude_action_hides_layout_saves(client):
    """存畫面位置會寫 precedence_layout_save；exclude_action 只是不回傳，資料仍在。"""
    if not await _seeded(client):
        pytest.skip("demo worksheet 未種（先跑 dev_seed_v2.py）")

    clone_r = await client.post(f"/api/v2/worksheets/{WS}/clone")
    assert clone_r.status_code == 200, clone_r.text
    new_ws_id = clone_r.json()["new_worksheet_id"]
    r = await client.put(
        f"/api/v2/worksheets/{new_ws_id}/precedence/layout",
        json={"layout": {"cards": {"cub1": {"x": 1, "y": 2}}}},
    )
    assert r.status_code == 200, r.text
    pv = (await client.get(f"/api/v2/worksheets/{new_ws_id}/versions")).json()["process_version_id"]

    params = {"entity_type": "process_version", "entity_id": pv}
    all_items = (await client.get("/api/v2/audit-log", params=params)).json()["items"]
    assert "precedence_layout_save" in {i["action"] for i in all_items}

    shown = (await client.get("/api/v2/audit-log", params={**params, "exclude_action": ["precedence_layout_save"]})).json()
    assert "precedence_layout_save" not in {i["action"] for i in shown["items"]}
    n_layout = sum(1 for i in all_items if i["action"] == "precedence_layout_save")
    assert shown["total"] == len(all_items) - n_layout  # total 也不含被排除的


async def test_list_exclude_action_two_values_and_unknown_action(client):
    """exclude_action 可重複帶多個值；不認得的 action 不報錯、也不影響結果。"""
    if not await _seeded(client):
        pytest.skip("demo worksheet 未種（先跑 dev_seed_v2.py）")

    new_ws_id = (await client.post(f"/api/v2/worksheets/{WS}/clone")).json()["new_worksheet_id"]
    r = await client.put(
        f"/api/v2/worksheets/{new_ws_id}/precedence/layout", json={"layout": {"cards": {"cub1": {"x": 1, "y": 2}}}},
    )
    assert r.status_code == 200, r.text
    pv = (await client.get(f"/api/v2/worksheets/{new_ws_id}/versions")).json()["process_version_id"]
    params = {"entity_type": "process_version", "entity_id": pv}
    base = (await client.get("/api/v2/audit-log", params=params)).json()
    actions = {i["action"] for i in base["items"]}
    assert "precedence_layout_save" in actions

    # 只有不存在的 action：結果與不排除相同
    unknown = (await client.get("/api/v2/audit-log", params={**params, "exclude_action": ["no_such_action"]})).json()
    assert unknown["total"] == base["total"]

    # 兩個值（一個真的、一個不存在）：真的被排除，不存在的無影響
    two = (await client.get(
        "/api/v2/audit-log", params={**params, "exclude_action": ["precedence_layout_save", "no_such_action"]},
    )).json()
    assert "precedence_layout_save" not in {i["action"] for i in two["items"]}
    assert two["total"] == base["total"] - sum(1 for i in base["items"] if i["action"] == "precedence_layout_save")

    # 兩個都是真的 action：兩個都排除
    if len(actions) >= 2:
        pair = sorted(actions)[:2]
        both = (await client.get("/api/v2/audit-log", params={**params, "exclude_action": pair})).json()
        assert not ({i["action"] for i in both["items"]} & set(pair))


async def test_list_action_params_have_length_limits(client):
    """action／exclude_action 有長度上限（單項 64 字元、最多 20 個），超過 → 422。"""
    ok = await client.get("/api/v2/audit-log", params={"action": "a" * 64})
    assert ok.status_code == 200, ok.text
    assert (await client.get("/api/v2/audit-log", params={"action": "a" * 65})).status_code == 422
    assert (await client.get("/api/v2/audit-log", params={"exclude_action": ["a" * 65]})).status_code == 422
    assert (await client.get("/api/v2/audit-log", params={"exclude_action": [f"x{i}" for i in range(20)]})).status_code == 200
    assert (await client.get("/api/v2/audit-log", params={"exclude_action": [f"x{i}" for i in range(21)]})).status_code == 422


async def test_layout_save_audit_is_throttled(client):
    """連續存位置只寫一筆 precedence_layout_save（距上次超過 10 分鐘才再寫）。"""
    if not await _seeded(client):
        pytest.skip("demo worksheet 未種（先跑 dev_seed_v2.py）")

    new_ws_id = (await client.post(f"/api/v2/worksheets/{WS}/clone")).json()["new_worksheet_id"]
    for x in range(3):
        r = await client.put(
            f"/api/v2/worksheets/{new_ws_id}/precedence/layout",
            json={"layout": {"cards": {"cub1": {"x": x, "y": 0}}}},
        )
        assert r.status_code == 200, r.text
    pv = (await client.get(f"/api/v2/worksheets/{new_ws_id}/versions")).json()["process_version_id"]
    items = (await client.get(
        "/api/v2/audit-log", params={"entity_type": "process_version", "entity_id": pv, "action": "precedence_layout_save"},
    )).json()["items"]
    assert len(items) == 1
