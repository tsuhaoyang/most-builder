"""解析結果寫進編輯區（ADR-038 D2／D3，W3）：真 DB＋真 app；外部 AI 用假的 port，不需要真 ai_service。

鎖住的事：
- 單句 `drafts/from-sentence`：同一句的 motion 同一組、`wi_group` 預設原句；外部 AI 成功＝ai_service（帶候選），
  沒試或降級＝rule_based；規則版本用工時表的；viewer 403；不能寫的工時表先擋，不花 AI 額度。
- 寫入檢查（取代 W1 的「AI 草稿一律不能寫入」）：解析不完整且 cycle 沒被補過 → 確認與寫入都 409 DRAFT_INCOMPLETE；
  補過就可以；外部 AI 草稿寫入後標 ai_external。
- 過期：規則版本基準不同、Excel 列輸入變了 → 寫入 409 DRAFT_STALE、整筆不寫、草稿退回待確認並記原因；重新確認後可寫入。
- 整份上傳：匯入綁了工時表時，parse job 每列解析完就寫進編輯區（帶 import_row_id，寫入後 provenance=imported）；
  重新解析取代沒人動過的草稿，有人動過的不動。
- migration v2_0053 的約束與 downgrade 拒絕條件用的計數。
"""
from __future__ import annotations

import copy
import importlib.util
import pathlib
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from ddm_v2.ai_integration import runtime as rt
from ddm_v2.ai_integration.errors import AiServiceErrorKind
from ddm_v2.ai_integration.mapper import map_content
from ddm_v2.ai_integration.ports import WiParseResult
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import WiRow
from ddm_v2.nlp.contracts import CycleDraft, ParseRunResult

pytestmark = pytest.mark.integration


def _load_migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0053_wi_draft_parse_meta.py"
    spec = importlib.util.spec_from_file_location("_v2_0053", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MIG = _load_migration()

BUNDLE = "most-wi-motion-parse-poc003"
GM_CYCLE = {
    "seq": "GM",
    "a0": {"reach_cm": 20},
    "g2": {"g_code": "g_grasp"},
    "a3": {"reach_cm": 25},
    "p5": {"p_base_code": "p_place_none"},
}
AI_MOTION = {
    "hand": "LH",
    "seq_kind": "GM",
    "sub_activity": "左手拿取假DIMM",
    "object": "假DIMM",
    "slots": {
        "s0_A": {"kind": "reach", "magnitude_cm": 35},
        "s1_B": "b_stand",
        "s2_G": "g_pick_sel",
        "s3": {"kind": "reach", "magnitude_cm": 2.5},
        "s4": None,
        "s5": {"base": "p_hold", "addon": ["a_align"]},
        "s6_A": {"kind": "reach", "magnitude_cm": 2.5},
    },
}


class _Port:
    def __init__(self, *, fail: AiServiceErrorKind | None = None):
        self.fail = fail
        self.requests: list = []

    async def parse(self, requests, *, allow_lists, lane):
        (req,) = requests
        self.requests.append(req)
        if self.fail is not None:
            return [WiParseResult(item_id=req.item_id, status="failed", error_kind=self.fail,
                                  provenance={"request_id": "req-fail", "upstream_code": "UPSTREAM_500"})]
        motions, issues = map_content({"motions": [copy.deepcopy(AI_MOTION)]}, allow_lists, source_text=req.wi_statement)
        return [WiParseResult(item_id=req.item_id, status="ok", motions=tuple(motions), issues=tuple(issues),
                              provenance={"request_id": "req-ok", "run_id": "run-up", "bundle_code": BUNDLE,
                                          "model_served": "model-x", "prompt_version": "pv-3"})]


def _install(port):
    rt.reset_for_tests(rt.AiRuntime(parser=port, enabled=True, available=True, service_bundle_code=BUNDLE))


@pytest.fixture(autouse=True)
def _reset_runtime(monkeypatch):
    import os

    for k in list(os.environ):
        if k.startswith("DDM_AI_SERVICE_"):
            monkeypatch.delenv(k, raising=False)
    rt.reset_for_tests()
    yield
    rt.reset_for_tests()


async def _seed_ws(db_session, *, status: str = "draft"):
    from ddm_v2.models.v2.org import Product, Site, Sku
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    site = Site(id=uuid.uuid4(), external_code=f"W3-{uuid.uuid4().hex[:6]}", name_zh="W3")
    db_session.add(site)
    await db_session.flush()
    product = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(product)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=product.id, sku_code=f"S-{uuid.uuid4().hex[:6]}", name_zh="S")
    db_session.add(sku)
    await db_session.flush()
    rs = await get_active_rule_set(db_session)
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status=status, created_by="IEC141289")
    ws = MostWorksheet(
        id=uuid.uuid4(), process_version_id=pv.id, status="draft", default_rule_set_id=rs.id,
        modeling_policy_version_id=MODELING_FACTORY_V1_ID, level_policy_version_id=LEVEL_FACTORY_V1_ID,
        revision_no=1,
    )
    db_session.add(pv)
    db_session.add(ws)
    await db_session.commit()
    return ws, rs


async def _user(client, role: str | None) -> dict:
    emp = f"UT_W3_{(role or 'viewer').upper()}_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users",
                          json={"employee_no": emp, "display_name": emp, "roles": [role] if role else []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


def _error(r) -> dict:
    return r.json()["error"]


async def _from_sentence(client, ws_id, **body):
    return await client.post(f"/api/v2/worksheets/{ws_id}/drafts/from-sentence",
                             json={"text": f"拿起假DIMM放到主板座上{uuid.uuid4().hex[:4]}", **body})


async def _drafts(client, ws_id) -> list[dict]:
    r = await client.get(f"/api/v2/worksheets/{ws_id}/drafts")
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _confirm_all(client, ws_id, base_revision=1):
    """唯一的確認與寫入入口（ADR-041 §1）。"""
    return await client.post(f"/api/v2/worksheets/{ws_id}/work-rows/confirm", json={"base_revision": base_revision})


async def _no_distance(db_session, ws_id):
    """這些測試不談距離：把工時表所有未寫入草稿標成「手動值」，免得被 distance_missing 擋下。"""
    await db_session.execute(text(
        "UPDATE wi_draft_rows SET content = content || '{\"distance_status\": \"manual\"}'::jsonb "
        "WHERE worksheet_id=:w AND status <> 'committed'"), {"w": ws_id})
    await db_session.commit()


async def _mark_confirmed(db_session, *draft_ids):
    """改版前先確認、還沒寫入的草稿（舊資料）：直接改資料庫造出那個狀態。"""
    await db_session.execute(text(
        "UPDATE wi_draft_rows SET status='confirmed', confirmed_by='IEC141289', confirmed_at=NOW() WHERE id = ANY(:ids)"),
        {"ids": [uuid.UUID(str(i)) for i in draft_ids]})
    await db_session.commit()


def _result(drafts: list[CycleDraft], *, provenance: dict | None = None) -> ParseRunResult:
    """測試用的解析結果（只填 drafts_from_parse 會讀的欄位）。"""
    return ParseRunResult.model_construct(
        run_id="", plan=SimpleNamespace(actions=[], normalized_text="", source_text=""), slot_candidates=[], drafts=drafts,
        routing_status="review", routing_reasons=[], provenance=provenance or {}, source_revision=None,
    )


COMPLETE = CycleDraft(action_id="a1", cycle=dict(GM_CYCLE), complete=True,
                      engine_result={"total_tmu": 1}, narrative="完整")
INCOMPLETE = CycleDraft(action_id="a2", cycle={"seq": "GM", "a0": {"reach_cm": 20}}, complete=False,
                        issues=["missing_core_g"])


async def _backend_parsed(db_session, ws_id, drafts, *, ai_status="ai_service", import_row=None):
    from ddm_v2.services.v2 import wi_draft_service as svc

    out = await svc.add_parsed_drafts(
        db_session, ws_id, _result(drafts), text="拿起零件放到治具", hand="RH", wi_group=None,
        ai_status=ai_status, actor="IEC141289", import_row=import_row,
    )
    await db_session.commit()
    return out


# ═════════ 單句 from-sentence ═════════

async def test_sentence_without_ai_goes_in_as_one_rule_based_group(client, db_session):
    ws, _ = await _seed_ws(db_session)
    r = await _from_sentence(client, ws.id, hand="RH")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["ai"]["status"] == "rule_based"
    items = body["items"]
    assert items and {d["group_key"] for d in items} == {body["group_key"]}
    assert [d["order_in_group"] for d in items] == list(range(len(items)))
    assert all(d["source"] == "rule_based" and d["status"] == "pending" for d in items)
    assert all(d["parse_snapshot"] is not None and d["content"]["hand"] == "RH" for d in items)
    sentence = items[0]["content"]["wi_group"]
    assert sentence.startswith("拿起假DIMM放到主板座上"), "wi_group 預設原句"
    assert all(d["source_rule_set_id"] is not None for d in items)


async def test_sentence_with_ai_is_ai_service_with_candidates(client, db_session):
    port = _Port()
    _install(port)
    ws, _ = await _seed_ws(db_session)
    r = await _from_sentence(client, ws.id, hand="LH", wi_group="  裝 DIMM  ")
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(port.requests) == 1
    assert body["ai"]["status"] == "ai_service" and body["ai"]["run_id"]
    items = body["items"]
    assert all(d["source"] == "ai_service" for d in items)
    assert all(d["content"]["wi_group"] == "裝 DIMM" for d in items)
    assert any(d["ai_candidates"] for d in items), "AI 候選存著，畫面才標得出哪些格是 AI 填的"
    assert all(d["ai_parse_run_id"] == body["ai"]["run_id"] for d in items)


async def test_sentence_ai_failure_degrades_to_rule_based(client, db_session):
    port = _Port(fail=AiServiceErrorKind.UNREACHABLE)
    _install(port)
    ws, _ = await _seed_ws(db_session)
    r = await _from_sentence(client, ws.id)
    assert r.status_code == 201, r.text
    assert r.json()["ai"]["status"] == "degraded"
    assert {d["source"] for d in r.json()["items"]} == {"rule_based"}


async def test_sentence_needs_analyst_and_an_editable_worksheet(client, db_session):
    port = _Port()
    _install(port)
    ws, _ = await _seed_ws(db_session)
    viewer = await _user(client, None)
    r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence", json={"text": "拿起"}, headers=viewer)
    assert r.status_code == 404, r.text  # Q2 改判：viewer 看不到別人的草稿
    approved, _ = await _seed_ws(db_session, status="approved")
    r = await _from_sentence(client, approved.id)
    assert r.status_code == 409, r.text
    assert port.requests == [], "不能寫的工時表先擋，不花 AI 額度"
    assert (await _from_sentence(client, uuid.uuid4())).status_code == 404
    r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence", json={"text": "拿起", "rule_set_code": "X"})
    assert r.status_code == 422, "規則版本取工時表的，不接受前端指定"


# ═════════ 寫入檢查 ═════════

async def test_incomplete_parse_cannot_be_confirmed_until_filled(client, db_session):
    ws, _ = await _seed_ws(db_session)
    complete, incomplete = await _backend_parsed(db_session, ws.id, [COMPLETE, INCOMPLETE])
    assert complete.parse_snapshot["complete"] is True and incomplete.parse_snapshot["complete"] is False
    await _no_distance(db_session, ws.id)

    r = await _confirm_all(client, ws.id)
    assert r.status_code == 409, r.text
    assert _error(r)["code"] == "ROWS_BLOCKED"
    assert _error(r)["detail"]["rows"] == [{"row_id": str(incomplete.id), "codes": ["parse_incomplete"]}]
    assert {d["status"] for d in await _drafts(client, ws.id)} == {"pending"}, "整筆不確認"

    # 只改敘述不算補齊
    content = dict(incomplete.content, narrative="改了敘述", distance_status="manual")
    assert (await client.patch(f"/api/v2/worksheet-drafts/{incomplete.id}", json={"content": content})).status_code == 200
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 409 and _error(r)["detail"]["rows"][0]["codes"] == ["parse_incomplete"]

    # 補齊 cycle → 可確認並寫入；外部 AI 草稿寫入後標 ai_external
    content = dict(incomplete.content, cycle=dict(GM_CYCLE), distance_status="manual")
    assert (await client.patch(f"/api/v2/worksheet-drafts/{incomplete.id}", json={"content": content})).status_code == 200
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 200, r.text
    rows = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all()
    assert len(rows) == 2 and {x.provenance for x in rows} == {"ai_external"}


async def test_the_write_step_still_refuses_incomplete_drafts_on_its_own(db_session):
    """第二道防線：就算列檢查被繞過（例：直接改 DB 把不完整的草稿標成已確認），寫入當下仍擋。"""
    from ddm_v2.services.v2 import wi_draft_service as svc

    ws, _ = await _seed_ws(db_session)
    ws_id = ws.id
    (d,) = await _backend_parsed(db_session, ws_id, [INCOMPLETE])
    await _mark_confirmed(db_session, d.id)
    with pytest.raises(svc.DraftIncomplete):
        await svc.commit_drafts(db_session, ws_id, base_revision=1, actor="IEC141289")
    await db_session.rollback()
    assert (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws_id))).scalars().all() == []


async def test_confirm_all_blocks_a_confirmed_incomplete_draft_left_by_the_old_flow(client, db_session):
    ws, _ = await _seed_ws(db_session)
    (d,) = await _backend_parsed(db_session, ws.id, [INCOMPLETE])
    await _mark_confirmed(db_session, d.id)
    await _no_distance(db_session, ws.id)
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 409 and _error(r)["code"] == "ROWS_BLOCKED", r.text
    assert (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalars().all() == []


async def test_nothing_parsed_still_leaves_a_placeholder_row(db_session):
    ws, _ = await _seed_ws(db_session)
    (d,) = await _backend_parsed(db_session, ws.id, [], ai_status="degraded")
    assert d.source == "rule_based" and d.parse_snapshot["complete"] is False
    assert "no_motion_parsed" in d.parse_snapshot["issues"]


def test_engine_reject_counts_as_incomplete():
    from ddm_v2.services.v2.wi_draft_service import drafts_from_parse

    rejected = CycleDraft(action_id="a", cycle=dict(GM_CYCLE), complete=True, engine_result=None,
                          issues=["engine_reject_E1"])
    (p,) = drafts_from_parse(_result([rejected]), text="t", hand=None, wi_group=None, ai_status="ai_service")
    assert p.snapshot["complete"] is False


def test_long_sentence_is_truncated_for_wi_group():
    from ddm_v2.services.v2.wi_draft_service import drafts_from_parse

    (p,) = drafts_from_parse(_result([COMPLETE]), text="字" * 300, hand=None, wi_group=None, ai_status="rule_based")
    assert len(p.item.content.wi_group) == 200 and p.snapshot["wi_group_truncated"] is True


# ═════════ 過期 ═════════

async def test_rule_set_baseline_change_makes_confirmed_drafts_stale(client, db_session):
    ws, _ = await _seed_ws(db_session)
    (d,) = await _backend_parsed(db_session, ws.id, [COMPLETE])
    await _no_distance(db_session, ws.id)
    await _mark_confirmed(db_session, d.id)  # 改版前已確認、還沒寫入的草稿
    # 模擬工時表改綁規則版本：草稿的基準與工時表不同
    await db_session.execute(text("UPDATE wi_draft_rows SET source_rule_set_id = NULL WHERE id=:i"), {"i": d.id})
    await db_session.commit()

    r = await _confirm_all(client, ws.id)
    assert r.status_code == 409, r.text
    assert _error(r)["code"] == "DRAFT_STALE"
    assert _error(r)["detail"]["drafts"] == [{"draft_id": str(d.id), "reason": "rule_set_changed"}]
    (after,) = await _drafts(client, ws.id)
    assert after["status"] == "pending" and after["stale_reason"] == "rule_set_changed"
    assert (await client.get(f"/api/v2/worksheets/{ws.id}")).json()["revision_no"] == 1, "這次寫入整筆作廢"

    # 再按一次「確認全部」＝以現在的規則版本為基準重新確認 → 寫入
    assert (await _confirm_all(client, ws.id)).status_code == 200
    (again,) = await _drafts(client, ws.id)
    assert again["stale_reason"] is None and again["status"] == "committed"
    assert again["source_rule_set_id"] == str(ws.default_rule_set_id)


async def _import_row(db_session, ws_id=None, *, description="拿起零件放到治具", hand="RH"):
    from ddm_v2.models.v2.import_staging import ExcelImport, ImportRow

    rec = ExcelImport(id=uuid.uuid4(), worksheet_id=ws_id, source_name="w3.xlsx", status="mapped",
                      raw_payload={"sheets": []}, sheet="Sheet1", header_row=0, column_map={"description": 0},
                      time_unit="sec", staged_rows=[{"_row": 1, "description": description, "hand": hand}],
                      imported_by="TEST")
    db_session.add(rec)
    await db_session.flush()
    row = ImportRow(id=uuid.uuid4(), import_id=rec.id, source_row_no=1,
                    normalized_data={"description": description, "hand": hand}, input_hash="h-1")
    db_session.add(row)
    await db_session.commit()
    return rec, row


async def test_changed_import_row_makes_drafts_stale_and_imported_provenance(client, db_session):
    ws, _ = await _seed_ws(db_session)
    rec, row = await _import_row(db_session)
    (d,) = await _backend_parsed(db_session, ws.id, [COMPLETE], ai_status="rule_based", import_row=row)
    assert d.import_row_id == row.id and d.parse_snapshot["import_input_hash"] == "h-1"
    await _no_distance(db_session, ws.id)
    await _mark_confirmed(db_session, d.id)  # 改版前已確認、還沒寫入的草稿
    await db_session.execute(text("UPDATE import_rows SET input_hash='h-2' WHERE id=:i"), {"i": row.id})
    await db_session.commit()

    r = await _confirm_all(client, ws.id)
    assert r.status_code == 409 and _error(r)["detail"]["drafts"][0]["reason"] == "import_row_changed", r.text
    assert (await _confirm_all(client, ws.id)).status_code == 200
    wr = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalar_one()
    assert wr.provenance == "imported" and wr.source_import_id == rec.id


# ═════════ 整份上傳 ═════════

async def _tick_all(client, import_id, code) -> dict:
    r = await client.post(f"/api/v2/imports/{import_id}/parse-jobs",
                          json={"rule_set_code": code, "idempotency_key": f"w3-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]
    body: dict = {}
    for _ in range(10):
        body = (await client.post(f"/api/v2/imports/{import_id}/parse-jobs/{job_id}/tick", json={"limit": 4})).json()
        if body["job"]["status"] in {"completed", "partial", "failed", "cancelled"}:
            break
    return body


async def test_parse_job_writes_into_the_bound_worksheet_drafts(client, db_session):
    from ddm_v2.models.v2.import_staging import ExcelImport

    ws, rs = await _seed_ws(db_session)
    rec = ExcelImport(id=uuid.uuid4(), worksheet_id=ws.id, source_name="w3.xlsx", status="mapped",
                      raw_payload={"sheets": []}, sheet="Sheet1", header_row=0, column_map={"description": 0},
                      time_unit="sec", imported_by="TEST",
                      staged_rows=[{"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}", "hand": "LH",
                                    "wi_group": "上料"},
                                   {"_row": 2, "description": f"放下零件{uuid.uuid4().hex[:4]}", "hand": "左手"}])
    db_session.add(rec)
    await db_session.commit()
    body = await _tick_all(client, rec.id, rs.code)
    assert body["job"]["processed"] == 2, body

    drafts = await _drafts(client, ws.id)
    assert drafts and all(d["import_row_id"] for d in drafts)
    assert {d["source"] for d in drafts} == {"rule_based"}, "批次的外部 AI 在 W3b"
    by_row: dict[str, list[dict]] = {}
    for d in drafts:
        by_row.setdefault(d["import_row_id"], []).append(d)
    assert len(by_row) == 2 and all(len({d["group_key"] for d in v}) == 1 for v in by_row.values())
    hands = {d["content"]["hand"] for d in drafts}
    assert hands <= {"LH", None}, "手別只收 LH／RH／BH"
    assert any(d["content"]["wi_group"] == "上料" for d in drafts), "Excel 的作業名稱欄優先"
    assert all(d["parse_snapshot"]["import_input_hash"] for d in drafts)


async def test_imported_drafts_follow_the_file_row_order_and_manual_ones_go_last(client, db_session):
    """解析完成順序不等於檔案順序：草稿依 source_row_no → order_in_group 排，手動新增的排最後。"""
    from ddm_v2.models.v2.import_staging import ExcelImport, ImportRow
    from ddm_v2.services.v2 import wi_draft_service as svc

    ws, rs = await _seed_ws(db_session)
    rec = ExcelImport(id=uuid.uuid4(), worksheet_id=ws.id, source_name="order.xlsx", status="mapped",
                      raw_payload={"sheets": []}, sheet="Sheet1", header_row=0, column_map={"description": 0},
                      time_unit="sec", imported_by="TEST",
                      staged_rows=[{"_row": n, "description": f"第{n}列{uuid.uuid4().hex[:4]}"} for n in (1, 2, 3, 4)])
    db_session.add(rec)
    await db_session.commit()
    await _tick_all(client, rec.id, rs.code)
    rows = (await db_session.execute(select(ImportRow).where(ImportRow.import_id == rec.id)
                                     .order_by(ImportRow.source_row_no))).scalars().all()
    assert len(rows) == 4
    # 手動新增一列（最早建立）
    assert (await client.post(f"/api/v2/worksheets/{ws.id}/drafts", json={"items": [{"content": {
        "cycle": GM_CYCLE, "narrative": "手動", "wi_group": "手動"}}]})).status_code == 201
    # 以倒序重新解析（模擬完成順序亂）：每列取代掉自己的草稿
    for row in reversed(rows):
        await svc.add_parsed_drafts(db_session, ws.id, _result([COMPLETE]), text="x", hand=None, wi_group=None,
                                    ai_status="rule_based", actor="IEC141289", import_row=row)
    await db_session.commit()
    items = await _drafts(client, ws.id)
    row_no = {str(r.id): r.source_row_no for r in rows}
    seq = [row_no.get(d["import_row_id"]) for d in items]
    assert seq == [1, 2, 3, 4, None], seq


async def test_reparse_replaces_untouched_drafts_and_keeps_touched_ones(client, db_session):
    from ddm_v2.models.v2.import_staging import ExcelImport

    ws, rs = await _seed_ws(db_session)
    rec = ExcelImport(id=uuid.uuid4(), worksheet_id=ws.id, source_name="w3.xlsx", status="mapped",
                      raw_payload={"sheets": []}, sheet="Sheet1", header_row=0, column_map={"description": 0},
                      time_unit="sec", imported_by="TEST",
                      staged_rows=[{"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}"},
                                   {"_row": 2, "description": f"放下零件{uuid.uuid4().hex[:4]}"}])
    db_session.add(rec)
    await db_session.commit()
    await _tick_all(client, rec.id, rs.code)
    first = await _drafts(client, ws.id)
    row_ids = sorted({d["import_row_id"] for d in first})
    touched = next(d for d in first if d["import_row_id"] == row_ids[0])
    content = dict(touched["content"], narrative="人改過")
    assert (await client.patch(f"/api/v2/worksheet-drafts/{touched['id']}", json={"content": content})).status_code == 200

    # 再解析一次同一列（直接呼叫服務，模擬重新解析）
    from ddm_v2.models.v2.import_staging import ImportRow
    from ddm_v2.services.v2 import wi_draft_service as svc

    for rid in row_ids:
        row = await db_session.get(ImportRow, uuid.UUID(rid))
        await svc.add_parsed_drafts(db_session, ws.id, _result([COMPLETE]), text="x", hand=None, wi_group=None,
                                    ai_status="rule_based", actor="IEC141289", import_row=row)
    await db_session.commit()
    second = await _drafts(client, ws.id)
    kept = [d for d in second if d["import_row_id"] == row_ids[0]]
    assert {d["id"] for d in kept} == {d["id"] for d in first if d["import_row_id"] == row_ids[0]}, "人動過的不動"
    replaced = [d for d in second if d["import_row_id"] == row_ids[1]]
    assert len(replaced) == 1 and replaced[0]["content"]["narrative"] == "完整", "沒人動過的被新結果取代"


async def test_parse_job_into_approved_worksheet_notes_it_and_still_finishes(client, db_session):
    """W5 起建 job 時就擋（409）；建立後工時表才被核准的情況，job 照跑完、草稿不寫並記原因。"""
    from ddm_v2.models.v2.ai_ops import AiParseJobItem
    from ddm_v2.models.v2.worksheet import ProcessVersion

    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}"}])
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs",
                          json={"rule_set_code": rs.code, "idempotency_key": f"w5-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]
    pv = await db_session.get(ProcessVersion, ws.process_version_id)
    pv.status = "approved"
    await db_session.commit()
    for _ in range(5):
        body = (await client.post(f"/api/v2/imports/{rec.id}/parse-jobs/{job_id}/tick", json={"limit": 4})).json()
        if body["job"]["status"] in {"completed", "partial", "failed"}:
            break
    assert body["job"]["processed"] == 1 and body["job"]["failed"] == 0, body
    assert (await db_session.execute(select(WiDraftRow).where(WiDraftRow.worksheet_id == ws.id))).scalars().all() == []
    items = (await db_session.execute(
        select(AiParseJobItem).where(AiParseJobItem.job_id == uuid.UUID(job_id)))).scalars().all()
    assert items[0].last_error["drafts"] == {"written": 0, "reason": "NotEditable"}


async def test_creating_a_job_validates_the_bound_worksheet(client, db_session, monkeypatch):
    """W5：目標工時表已核准 → 409；規則版本不同 → 409 帶 expected；編輯區滿了 → 422。不讓整批跑完才發現寫不進去。"""
    from ddm_v2.models.v2.rule_set import RuleSet
    from ddm_v2.services.v2 import wi_draft_service as drafts_svc

    approved, rs = await _seed_ws(db_session, status="approved")
    rec = await _bound_import(db_session, approved.id, [{"_row": 1, "description": "拿起零件"}])
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs", json={"rule_set_code": rs.code})
    assert r.status_code == 409, r.text

    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": "拿起零件"}])
    monkeypatch.setattr(drafts_svc, "MAX_DRAFTS_PER_WORKSHEET", 0)
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs", json={"rule_set_code": rs.code})
    assert r.status_code == 422, r.text
    monkeypatch.undo()

    other = (await db_session.execute(select(RuleSet).where(RuleSet.id != rs.id).limit(1))).scalar_one_or_none()
    if other is None:
        pytest.skip("DB 只有一個 rule_set：規則版本不同的情境無法測")
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs", json={"rule_set_code": other.code})
    assert r.status_code == 409 and r.json()["error"]["detail"]["expected"] == rs.code, r.text


async def test_job_items_list_rows_without_drafts(client, db_session):
    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [
        {"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}"},
        {"_row": 2, "description": "長" * 2001},
    ])
    body = await _tick_all(client, rec.id, rs.code)
    r = await client.get(f"/api/v2/imports/{rec.id}/parse-jobs/{body['job']['id']}/items")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["source_row_no"] for i in items] == [1, 2]
    assert items[0]["has_drafts"] is True and items[0]["reason"] is None
    assert items[1]["has_drafts"] is False and items[1]["reason"] == "text_too_long"
    assert len(items[1]["description"]) == 200


# ═════════ migration ═════════

async def test_migration_constraint_and_downgrade_count(db_session):
    ws, _ = await _seed_ws(db_session)
    (d,) = await _backend_parsed(db_session, ws.id, [COMPLETE])
    with pytest.raises(Exception, match="ck_wi_draft_rows_stale_reason"):
        await db_session.execute(text("UPDATE wi_draft_rows SET stale_reason='bogus' WHERE id=:i"), {"i": d.id})
    await db_session.rollback()
    assert (await db_session.execute(text(MIG.SQL_COUNT_META))).scalar_one() >= 1


async def test_full_workspace_is_refused_before_spending_ai_quota(client, db_session, monkeypatch):
    from ddm_v2.services.v2 import wi_draft_service as svc

    port = _Port()
    _install(port)
    ws, _ = await _seed_ws(db_session)
    monkeypatch.setattr(svc, "MAX_DRAFTS_PER_WORKSHEET", 0)
    r = await _from_sentence(client, ws.id)
    assert r.status_code == 422, r.text
    assert port.requests == [], "編輯區滿了先擋，不花 AI 額度"


# ═════════ 降級原因與快取規則（2026-11-24 真實量測後） ═════════

class _VersionedPort(_Port):
    """可切換 prompt_version 與是否回空 motions 的假 port。"""

    def __init__(self):
        super().__init__()
        self.prompt_version = "pv-3"
        self.empty = False

    async def parse(self, requests, *, allow_lists, lane):
        (req,) = requests
        self.requests.append(req)
        raw = {"motions": []} if self.empty else {"motions": [copy.deepcopy(AI_MOTION)]}
        try:
            motions, issues = map_content(raw, allow_lists, source_text=req.wi_statement)
        except Exception as exc:  # noqa: BLE001  同 adapter：mapper 的 AiServiceError 轉成 failed
            from ddm_v2.ai_integration.errors import AiServiceError

            assert isinstance(exc, AiServiceError)
            return [WiParseResult(item_id=req.item_id, status="failed", error_kind=exc.kind,
                                  provenance={"request_id": "req-x", "upstream_code": exc.upstream_code})]
        return [WiParseResult(item_id=req.item_id, status="ok", motions=tuple(motions), issues=tuple(issues),
                              provenance={"request_id": "req-ok", "run_id": f"run-{uuid.uuid4().hex[:6]}",
                                          "bundle_code": BUNDLE, "model_served": "model-x",
                                          "prompt_version": self.prompt_version})]


async def test_no_motion_degrades_with_a_readable_reason(client, db_session):
    port = _VersionedPort()
    port.empty = True
    _install(port)
    ws, _ = await _seed_ws(db_session)
    r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence", json={"text": "依照SOP完成其餘作業"})
    assert r.status_code == 201, r.text
    ai = r.json()["ai"]
    assert ai["status"] == "degraded"
    assert ai["reason"] == {"error_kind": "no_motion", "upstream_code": "NO_MOTION"}
    assert r.json()["items"], "降級的結果照樣進編輯區"


async def test_cache_misses_after_ai_service_changes_prompt_version(client, db_session):
    port = _VersionedPort()
    _install(port)
    ws, _ = await _seed_ws(db_session)
    url = f"/api/v2/worksheets/{ws.id}/drafts/from-sentence"
    a, b = f"左手拿起螺絲{uuid.uuid4().hex[:4]}", f"右手放下螺絲{uuid.uuid4().hex[:4]}"
    assert (await client.post(url, json={"text": a})).status_code == 201
    assert (await client.post(url, json={"text": a})).status_code == 201
    assert len(port.requests) == 1, "同一版本：第二次命中快取"
    port.prompt_version = "pv-4"
    assert (await client.post(url, json={"text": b})).status_code == 201  # 新句子外送，得知版本變了
    assert len(port.requests) == 2
    assert (await client.post(url, json={"text": a})).status_code == 201
    assert len(port.requests) == 3, "版本變了之後舊快取不再命中"
    assert (await client.post(url, json={"text": a})).status_code == 201
    assert len(port.requests) == 3, "新版本的結果又會被快取"


async def test_operational_degrade_reasons_hide_the_code(client, db_session):
    """維運類分類（例：回應形狀不符）回前端只有分類，不帶內部代碼。"""
    from ddm_v2.ai_integration.errors import AiServiceErrorKind

    class _Broken(_Port):
        async def parse(self, requests, *, allow_lists, lane):
            (req,) = requests
            self.requests.append(req)
            return [WiParseResult(item_id=req.item_id, status="failed", error_kind=AiServiceErrorKind.CONTRACT_MISMATCH,
                                  provenance={"request_id": "req-b", "upstream_code": "MAPPER_REJECTED"})]

    _install(_Broken())
    ws, _ = await _seed_ws(db_session)
    r = await _from_sentence(client, ws.id)
    assert r.status_code == 201, r.text
    assert r.json()["ai"]["reason"] == {"error_kind": "contract_mismatch", "upstream_code": None}


async def test_no_reason_when_not_degraded(client, db_session):
    ws, _ = await _seed_ws(db_session)
    r = await _from_sentence(client, ws.id)
    assert r.json()["ai"]["status"] == "rule_based" and r.json()["ai"]["reason"] is None


# ═════════ W3b：整份上傳走外部 AI（batch lane）、逐列交易、Excel 數量 ═════════

class _LanePort(_Port):
    def __init__(self, *, fail=None):
        super().__init__(fail=fail)
        self.lanes: list[str] = []

    async def parse(self, requests, *, allow_lists, lane):
        self.lanes.append(lane)
        return await super().parse(requests, allow_lists=allow_lists, lane=lane)


async def _bound_import(db_session, ws_id, rows, imported_by="TEST"):
    from ddm_v2.models.v2.import_staging import ExcelImport

    rec = ExcelImport(id=uuid.uuid4(), worksheet_id=ws_id, source_name="w3b.xlsx", status="mapped",
                      raw_payload={"sheets": []}, sheet="Sheet1", header_row=0, column_map={"description": 0},
                      time_unit="sec", imported_by=imported_by, staged_rows=rows)
    db_session.add(rec)
    await db_session.commit()
    return rec


async def test_batch_uses_external_ai_on_the_batch_lane_one_row_per_tick(client, db_session):
    port = _LanePort()
    _install(port)
    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [
        {"_row": 1, "description": f"左手拿起螺絲{uuid.uuid4().hex[:4]}", "hand": "LH"},
        {"_row": 2, "description": f"右手放下螺絲{uuid.uuid4().hex[:4]}", "hand": "RH"},
    ])
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs",
                          json={"rule_set_code": rs.code, "idempotency_key": f"w3b-{uuid.uuid4().hex}"})
    job_id = r.json()["id"]
    first = (await client.post(f"/api/v2/imports/{rec.id}/parse-jobs/{job_id}/tick", json={"limit": 4})).json()
    assert first["processed_now"] == 1, "外部 AI 一次只認領一列"
    for _ in range(5):
        st = (await client.post(f"/api/v2/imports/{rec.id}/parse-jobs/{job_id}/tick", json={"limit": 4})).json()
        if st["job"]["status"] in {"completed", "partial", "failed"}:
            break
    assert st["job"]["processed"] == 2, st
    assert port.lanes == ["batch", "batch"]
    drafts = await _drafts(client, ws.id)
    assert drafts and {d["source"] for d in drafts} == {"ai_service"}
    assert all(d["import_row_id"] and d["ai_parse_run_id"] for d in drafts)


async def test_batch_ai_failure_degrades_and_still_writes_drafts(client, db_session):
    port = _LanePort(fail=AiServiceErrorKind.UNREACHABLE)
    _install(port)
    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}"}])
    body = await _tick_all(client, rec.id, rs.code)
    assert body["job"]["status"] in {"completed", "partial"} and body["job"]["failed"] == 0, body
    drafts = await _drafts(client, ws.id)
    assert drafts and {d["source"] for d in drafts} == {"rule_based"}
    from ddm_v2.models.v2.ai_ops import AiParseJobItem

    (item,) = (await db_session.execute(
        select(AiParseJobItem).where(AiParseJobItem.job_id == uuid.UUID(body["job"]["id"])))).scalars().all()
    assert item.last_error["ai"]["error_kind"] == "unreachable"


async def test_batch_stays_rule_based_when_the_requester_lost_analyst(client, db_session):
    from ddm_v2.models.v2.auth import AppUser

    port = _LanePort()
    _install(port)
    ws, rs = await _seed_ws(db_session)
    emp = f"UT_W3B_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users", json={"employee_no": emp, "display_name": emp, "roles": ["analyst"]})
    assert r.status_code == 200, r.text
    h = {"X-Username": emp}
    from _ownership import set_owner

    await set_owner(db_session, ws.id, emp)  # ADR-047 5b：analyst 要擁有這份工時表、且是匯入的上傳者
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}"}],
                              imported_by=emp)
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs", headers=h,
                          json={"rule_set_code": rs.code, "idempotency_key": f"w3b-{uuid.uuid4().hex}"})
    assert r.status_code == 201, r.text
    user = (await db_session.execute(select(AppUser).where(AppUser.employee_no == emp))).scalar_one()
    user.roles = []
    await db_session.commit()
    job_id = r.json()["id"]
    for _ in range(5):
        st = (await client.post(f"/api/v2/imports/{rec.id}/parse-jobs/{job_id}/tick", json={"limit": 4})).json()
        if st["job"]["status"] in {"completed", "partial", "failed"}:
            break
    assert port.requests == [], "建立者已不是 analyst：不外送"


async def test_excel_quantity_is_recorded_on_import_drafts(client, db_session):
    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [
        {"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}", "quantity": 2.5},
    ])
    await _tick_all(client, rec.id, rs.code)
    drafts = await _drafts(client, ws.id)
    assert drafts
    q = drafts[0]["parse_snapshot"]["quantity"]
    assert (q["rule"], q["applied"], q["reason"]) == ("4", False, "excel_quantity_invalid")
    assert drafts[0]["content"]["frequency"] == 1


async def test_a_failing_row_does_not_break_the_next_row_in_the_same_tick(client, db_session, monkeypatch):
    """逐列交易：第一列例外（rollback 讓 session 內物件全部失效），同一次 tick 的第二列照樣成功。

    測試的 session 是 savepoint 模式，rollback 不會讓所有物件失效；這裡在例外前 `expire_all()` 模擬正式環境。
    """
    from ddm_v2.models.v2.ai_ops import AiParseJobItem
    from ddm_v2.services.v2 import wi_ai_service

    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [
        {"_row": 1, "description": f"會失敗的列{uuid.uuid4().hex[:4]}"},
        {"_row": 2, "description": f"放下零件{uuid.uuid4().hex[:4]}"},
    ])
    real = wi_ai_service.parse_interactive
    calls = {"n": 0}

    async def flaky(session, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            session.expire_all()
            raise RuntimeError("boom")
        return await real(session, **kw)

    monkeypatch.setattr(wi_ai_service, "parse_interactive", flaky)
    r = await client.post(f"/api/v2/imports/{rec.id}/parse-jobs",
                          json={"rule_set_code": rs.code, "idempotency_key": f"w3b-{uuid.uuid4().hex}"})
    job_id = r.json()["id"]
    out = (await client.post(f"/api/v2/imports/{rec.id}/parse-jobs/{job_id}/tick", json={"limit": 2})).json()
    assert out["processed_now"] == 1, out
    items = {i.import_row_id: i for i in (await db_session.execute(
        select(AiParseJobItem).where(AiParseJobItem.job_id == uuid.UUID(job_id)))).scalars()}
    statuses = sorted(i.status for i in items.values())
    assert statuses[0] == "queued" and statuses[1] in {"ready", "review"}, statuses
    assert len(await _drafts(client, ws.id)) >= 1



async def test_blank_drafts_from_import_rows(client, db_session):
    """沒有草稿的 Excel 列 → 後端建空白草稿：帶出處、佔位 cycle、補齊前不能確認、重按不重複、別的工時表的列 404。"""
    ws, rs = await _seed_ws(db_session)
    long_text = "長" * 2001
    rec = await _bound_import(db_session, ws.id, [
        {"_row": 1, "description": long_text, "hand": "LH", "wi_group": "上料"},
    ])
    body = await _tick_all(client, rec.id, rs.code)
    items = (await client.get(f"/api/v2/imports/{rec.id}/parse-jobs/{body['job']['id']}/items")).json()["items"]
    (row,) = items
    assert row["has_drafts"] is False
    url = f"/api/v2/worksheets/{ws.id}/drafts/blank-from-import"
    r = await client.post(url, json={"import_row_ids": [row["import_row_id"]]})
    assert r.status_code == 201, r.text
    (d,) = r.json()["items"]
    assert d["source"] == "imported" and d["import_row_id"] == row["import_row_id"]
    assert d["content"]["hand"] == "LH" and d["content"]["wi_group"] == "上料"
    assert len(d["content"]["narrative"]) == 2000
    assert d["parse_snapshot"]["complete"] is False
    await _no_distance(db_session, ws.id)
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 409 and _error(r)["code"] == "ROWS_BLOCKED", "補齊格位前不能確認"
    assert _error(r)["detail"]["rows"] == [{"row_id": d["id"], "codes": ["parse_incomplete"]}]
    again = await client.post(url, json={"import_row_ids": [row["import_row_id"]]})
    assert again.status_code == 201 and again.json()["items"] == [], "已有草稿：不重複建"
    items = (await client.get(f"/api/v2/imports/{rec.id}/parse-jobs/{body['job']['id']}/items")).json()["items"]
    assert items[0]["has_drafts"] is True

    other_ws, _ = await _seed_ws(db_session)
    r = await client.post(f"/api/v2/worksheets/{other_ws.id}/drafts/blank-from-import",
                          json={"import_row_ids": [row["import_row_id"]]})
    assert r.status_code == 404, "別的工時表的匯入列不能拿來建"

    # 補齊後確認、寫入：來源是 imported、帶匯入出處
    content = dict(d["content"], cycle=dict(GM_CYCLE), distance_status="manual")
    assert (await client.patch(f"/api/v2/worksheet-drafts/{d['id']}", json={"content": content})).status_code == 200
    assert (await _confirm_all(client, ws.id)).status_code == 200
    wr = (await db_session.execute(select(WiRow).where(WiRow.worksheet_id == ws.id))).scalar_one()
    assert wr.provenance == "imported" and wr.source_import_id == rec.id


async def test_job_items_need_analyst_and_the_right_import(client, db_session):
    ws, rs = await _seed_ws(db_session)
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": f"拿起零件{uuid.uuid4().hex[:4]}"}])
    body = await _tick_all(client, rec.id, rs.code)
    viewer = await _user(client, None)
    url = f"/api/v2/imports/{rec.id}/parse-jobs/{body['job']['id']}/items"
    assert (await client.get(url, headers=viewer)).status_code == 404  # ADR-047 5b：別人的匯入，守門先於角色門檻
    other = await _bound_import(db_session, ws.id, [{"_row": 1, "description": "x"}])
    assert (await client.get(f"/api/v2/imports/{other.id}/parse-jobs/{body['job']['id']}/items")).status_code == 404


# ═════════ ADR-049 D6：AI 拆解的 MOST 端緩解（語意守門、相鄰重複、raw response）═════════

TEAR_CM = {
    "hand": "RH", "seq_kind": "CM", "sub_activity": "Tighten screw", "object": "screw",
    "slots": {"s0_A": None, "s1_B": None, "s2_G": "g_grasp", "s3": "m_teartape", "s4": None, "s5": None, "s6_A": None},
}


class _ContentPort(_Port):
    """回指定 content 的假 port；raw_response 與正式 adapter 同一個函式組出。"""

    def __init__(self, content):
        super().__init__()
        self.content = content

    async def parse(self, requests, *, allow_lists, lane):
        from ddm_v2.ai_integration.raw_response import build_raw_response

        (req,) = requests
        self.requests.append(req)
        motions, issues = map_content(copy.deepcopy(self.content), allow_lists, source_text=req.wi_statement)
        return [WiParseResult(item_id=req.item_id, status="ok", motions=tuple(motions), issues=tuple(issues),
                              raw_response=build_raw_response(self.content, BUNDLE),
                              provenance={"request_id": "req-ok", "run_id": f"run-{uuid.uuid4().hex[:8]}",
                                          "bundle_code": BUNDLE, "model_served": "model-x", "prompt_version": "pv-3"})]


async def _sentence_with(client, db_session, sentence, motions):
    port = _ContentPort({"motions": motions})
    _install(port)
    ws, _ = await _seed_ws(db_session)
    r = await client.post(f"/api/v2/worksheets/{ws.id}/drafts/from-sentence",
                          json={"text": f"{sentence} {uuid.uuid4().hex[:4]}", "hand": "RH"})
    assert r.status_code == 201, r.text
    return ws, r.json()


def _issue_names(item):
    return (item["parse_snapshot"] or {}).get("issues") or []


async def test_tighten_screws_split_into_teartape_is_marked_for_review_and_the_repeat_is_flagged(client, db_session):
    ws, body = await _sentence_with(client, db_session, "Tighten screws", [TEAR_CM, TEAR_CM, {**TEAR_CM, "slots": {
        **TEAR_CM["slots"], "s3": "m_rotate"}}])
    items = body["items"]
    assert len(items) == 3
    assert "ai_semantic_mismatch:m_teartape" in _issue_names(items[0])
    assert "ai_possible_duplicate" not in _issue_names(items[0])
    names = _issue_names(items[1])
    assert "ai_semantic_mismatch:m_teartape" in names and "ai_possible_duplicate" in names
    assert "ai_semantic_mismatch:m_teartape" not in _issue_names(items[2]), "m_rotate 沒有規則，不標"
    assert "ai_possible_duplicate" not in _issue_names(items[2]), "內容不同不算重複"
    # 只標記：草稿照舊建立、cycle 不被改（不丟棄 AI 結果）
    assert all(it["content"]["cycle"]["seq"] == "CM" for it in items)


async def test_marks_show_as_hint_issues_on_work_rows_and_do_not_block_confirmation(client, db_session):
    ws, body = await _sentence_with(client, db_session, "Tighten screws", [TEAR_CM, TEAR_CM])
    r = await client.get(f"/api/v2/worksheets/{ws.id}/work-rows")
    assert r.status_code == 200, r.text
    rows = r.json()["items"]
    hints = [(i["code"], i["severity"]) for row in rows for i in row["issues"] if i["severity"] == "hint"]
    assert ("ai_semantic_mismatch", "hint") in hints and ("ai_possible_duplicate", "hint") in hints
    sem = next(i for row in rows for i in row["issues"] if i["code"] == "ai_semantic_mismatch")
    assert sem["detail"] == {"codes": ["m_teartape"]}
    assert not any(i["code"] in ("ai_semantic_mismatch", "ai_possible_duplicate") and i["severity"] == "block"
                   for row in rows for i in row["issues"])


async def test_remove_the_protective_film_with_teartape_is_not_marked(client, db_session):
    ws, body = await _sentence_with(client, db_session, "Remove the protective film", [TEAR_CM])
    assert not [i for it in body["items"] for i in _issue_names(it) if i.startswith("ai_semantic")]
    rows = (await client.get(f"/api/v2/worksheets/{ws.id}/work-rows")).json()["items"]
    assert not [i for row in rows for i in row["issues"] if i["severity"] == "hint"]


async def test_raw_response_is_stored_with_the_run_and_not_returned_to_the_client(client, db_session):
    from ddm_v2.models.v2.ai_ops import AiParseRun

    ws, body = await _sentence_with(client, db_session, "Tighten screws", [TEAR_CM])
    run = await db_session.get(AiParseRun, uuid.UUID(body["ai"]["run_id"]))
    assert run.llm_raw_response["bundle_code"] == BUNDLE
    assert run.llm_raw_response["motions"] == [TEAR_CM] and run.llm_raw_response["truncated"] is False
    assert "wi_statement" not in run.llm_raw_response and "Tighten screws" not in str(run.llm_raw_response)
    assert "llm_raw_response" not in str(body) and "m_teartape\"" not in str(body["ai"])


async def test_oversized_raw_response_is_replaced_by_a_marker(client, db_session):
    from ddm_v2.ai_integration.raw_response import MAX_RAW_BYTES, MAX_STR_CHARS
    from ddm_v2.models.v2.ai_ops import AiParseRun

    # 每個 motion 的未知欄位不進 plan，卻會進原文；單欄上限 500 字，所以用多個欄位：20 個 motion × 約 4.2KB 超過 64KB
    fat = {**TEAR_CM, **{f"padding{i}": "x" * MAX_STR_CHARS for i in range(8)}}
    n = 20
    _ws, body = await _sentence_with(client, db_session, "Tighten screws", [fat] * n)
    run = await db_session.get(AiParseRun, uuid.UUID(body["ai"]["run_id"]))
    assert run.llm_raw_response["truncated"] is True and run.llm_raw_response["motions"] is None
    assert run.llm_raw_response["bytes"] > MAX_RAW_BYTES and run.llm_raw_response["motion_count"] == n


# ═════════ ADR-049 A3／A4：數量建議（一次拿 N 個、用工具鎖 N 顆）═════════

SCREW_FIX_CM = {
    "hand": "RH", "seq_kind": "CM", "sub_activity": "Tighten screws", "object": "screws",
    "slots": {"s0_A": None, "s1_B": None, "s2_G": "g_grasp", "s3": None, "s4": "x_screw_fix", "s5": None, "s6_A": None},
}
PICK_GM = {
    "hand": "RH", "seq_kind": "GM", "sub_activity": "Pick up screws", "object": "screws",
    "slots": {"s0_A": None, "s1_B": None, "s2_G": "g_grasp", "s3_A": None, "s4_B": None, "s5_P": None, "s6_A": None},
}


async def _hint_rows(client, ws_id, code):
    rows = (await client.get(f"/api/v2/worksheets/{ws_id}/work-rows")).json()["items"]
    return [(row, i) for row in rows for i in row["issues"] if i["code"] == code]


async def test_repeat_suggestion_is_recorded_shown_as_hint_and_changes_nothing(client, db_session):
    ws, body = await _sentence_with(client, db_session, "用起子鎖 8 顆螺絲", [SCREW_FIX_CM])
    (item,) = body["items"]
    snap = item["parse_snapshot"]
    assert snap["repeat_suggestion"]["n"] == 8 and snap["repeat_suggestion"]["slot"] == "x4"
    assert item["content"]["frequency"] == 1
    assert (item["content"]["cycle"].get("x4") or {}).get("repeat_count") in (None, 1), "只建議，不自動套用"
    ((row, issue),) = await _hint_rows(client, ws.id, "repeat_suggestion")
    assert (issue["severity"], issue["detail"]["n"], issue["detail"]["slot"]) == ("hint", 8, "x4")


async def test_adopting_sets_the_repeat_count_and_the_engine_tmu_follows(client, db_session):
    ws, body = await _sentence_with(client, db_session, "用起子鎖 8 顆螺絲", [SCREW_FIX_CM])
    (item,) = body["items"]
    cycle = item["content"]["cycle"]
    base = (await client.post("/api/v2/minimost/calculate", json=cycle)).json()
    adopted = {**cycle, "x4": {**cycle["x4"], "repeat_count": 8}}
    r = await client.patch(f"/api/v2/worksheet-drafts/{item['id']}", json={"content": {**item["content"], "cycle": adopted}})
    assert r.status_code == 200, r.text
    assert r.json()["content"]["cycle"]["x4"]["repeat_count"] == 8
    after = (await client.post("/api/v2/minimost/calculate", json=adopted)).json()
    assert after["total_tmu"] - base["total_tmu"] == pytest.approx(7 * 6)  # x_screw_fix 0.216 秒＝6 TMU，重複 8 次多 7 次
    assert await _hint_rows(client, ws.id, "repeat_suggestion") == [], "人採用（改過內容）就不再顯示"
    await _no_distance(db_session, ws.id)
    r = await _confirm_all(client, ws.id)
    assert r.status_code == 200, r.text
    written = [x for x in (await client.get(f"/api/v2/worksheets/{ws.id}/work-rows")).json()["items"] if x["kind"] == "row"]
    assert written[0]["total_tmu"] == pytest.approx(after["total_tmu"])


async def test_use_the_sentence_n_as_frequency_instead_also_clears_the_hint(client, db_session):
    ws, body = await _sentence_with(client, db_session, "用起子鎖 8 顆螺絲", [SCREW_FIX_CM])
    (item,) = body["items"]
    r = await client.patch(f"/api/v2/worksheet-drafts/{item['id']}", json={"content": {**item["content"], "frequency": 8}})
    assert r.status_code == 200, r.text
    assert await _hint_rows(client, ws.id, "repeat_suggestion") == []


async def test_dismiss_is_recorded_idempotent_and_is_not_an_edit(client, db_session):
    ws, body = await _sentence_with(client, db_session, "用起子鎖 8 顆螺絲", [SCREW_FIX_CM])
    (item,) = body["items"]
    url = f"/api/v2/worksheets/{ws.id}/rows/{item['id']}/dismiss-hint"
    missing = await client.post(url, json={"code": "object_count"})
    assert missing.status_code == 409, "沒有這個建議"
    assert "沒有可略過的提示" in str(missing.json()) and "沒有需要核對的代碼" not in str(missing.json())
    assert (await client.post(url, json={"code": "ai_unknown_code"})).status_code == 422
    r = await client.post(url, json={"code": "repeat_suggestion"})
    assert r.status_code == 200 and r.json()["recorded"] is True
    assert (await client.post(url, json={"code": "repeat_suggestion"})).json()["recorded"] is False
    assert await _hint_rows(client, ws.id, "repeat_suggestion") == []
    d = next(x for x in await _drafts(client, ws.id) if x["id"] == item["id"])
    assert d["parse_snapshot"]["dismissed"] == ["repeat_suggestion"]
    assert d["content"] == item["content"], "略過不改內容"
    ev = (await client.get(f"/api/v2/worksheets/{ws.id}/rows/{item['id']}/events")).json()["items"]
    assert any(e["detail"].get("dismissed_hint") == "repeat_suggestion" and not e["changes"] for e in ev)
    viewer = await _user(client, None)
    assert (await client.post(url, json={"code": "repeat_suggestion"}, headers=viewer)).status_code in (403, 404)


async def test_dismiss_does_not_count_as_a_human_edit_for_other_hints(client, db_session):
    """略過數量提示不能順便放行 ai_unknown_code，也不能讓同一列的其他提示消失。"""
    from ddm_v2.services.v2 import row_checks as rc

    ws, body = await _sentence_with(client, db_session, "用起子鎖 8 顆螺絲", [SCREW_FIX_CM])
    (item,) = body["items"]
    await client.post(f"/api/v2/worksheets/{ws.id}/rows/{item['id']}/dismiss-hint", json={"code": "repeat_suggestion"})
    assert await rc.substantive_edits(db_session, ws.id, [uuid.UUID(item["id"])]) == set()


async def test_excel_quantity_is_left_blank_for_the_repeat_suggestion_and_for_pick_up_n(client, db_session):
    port = _ContentPort({"motions": [SCREW_FIX_CM]})
    _install(port)
    ws, rs = await _seed_ws(db_session)
    tag = uuid.uuid4().hex[:4]
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": f"用起子鎖 8 顆螺絲 {tag}", "quantity": 8}])
    await _tick_all(client, rec.id, rs.code)
    (d,) = await _drafts(client, ws.id)
    assert d["content"]["frequency"] == 1
    q = d["parse_snapshot"]["quantity"]
    assert (q["rule"], q["applied"], q["reason"]) == ("5", False, "repeat_suggested")
    assert d["parse_snapshot"]["repeat_suggestion"]["n"] == 8

    _install(_ContentPort({"motions": [PICK_GM]}))
    ws2, rs2 = await _seed_ws(db_session)
    rec2 = await _bound_import(db_session, ws2.id, [{"_row": 1, "description": f"一次拿 4 個螺絲 {tag}", "quantity": 4}])
    await _tick_all(client, rec2.id, rs2.code)
    (d2,) = await _drafts(client, ws2.id)
    assert d2["content"]["frequency"] == 1
    assert d2["parse_snapshot"]["object_count"]["n"] == 4
    assert d2["parse_snapshot"]["quantity"]["reason"] == "object_count_not_frequency"
    ((_row, issue),) = await _hint_rows(client, ws2.id, "object_count")
    assert issue["severity"] == "hint" and issue["detail"]["n"] == 4
    url = f"/api/v2/worksheets/{ws2.id}/rows/{d2['id']}/dismiss-hint"
    assert (await client.post(url, json={"code": "object_count"})).json()["recorded"] is True
    assert await _hint_rows(client, ws2.id, "object_count") == []


async def test_reparse_keeps_a_dismissed_row_and_replaces_an_untouched_one(client, db_session):
    from ddm_v2.models.v2.import_staging import ImportRow

    _install(_ContentPort({"motions": [SCREW_FIX_CM]}))
    ws, rs = await _seed_ws(db_session)
    tag = uuid.uuid4().hex[:4]
    rec = await _bound_import(db_session, ws.id, [{"_row": 1, "description": f"用起子鎖 8 顆螺絲 {tag}"},
                                                   {"_row": 2, "description": f"用起子鎖 6 顆螺絲 {tag}"}])
    await _tick_all(client, rec.id, rs.code)
    first = await _drafts(client, ws.id)
    assert len(first) == 2
    dismissed = first[0]
    await client.post(f"/api/v2/worksheets/{ws.id}/rows/{dismissed['id']}/dismiss-hint", json={"code": "repeat_suggestion"})
    from ddm_v2.services.v2 import wi_draft_service as svc

    for d in first:
        row = await db_session.get(ImportRow, uuid.UUID(d["import_row_id"]))
        await svc.add_parsed_drafts(db_session, ws.id, _result([COMPLETE]), text="x", hand=None, wi_group=None,
                                    ai_status="rule_based", actor="IEC141289", import_row=row)
    await db_session.commit()
    second = {d["id"]: d for d in await _drafts(client, ws.id)}
    assert dismissed["id"] in second and second[dismissed["id"]]["parse_snapshot"]["dismissed"] == ["repeat_suggestion"]
    other = next(d for d in first if d["id"] != dismissed["id"])
    assert other["id"] not in second, "沒人動過的被重新解析取代（建議跟著新結果重算）"
    assert (await _hint_rows(client, ws.id, "repeat_suggestion")) == []
