"""詞彙名稱英文翻譯（ADR-040 D4，V5 第二刀）：真 DB＋真 app；ai_service 用假 client（duck-typed）。

鎖住的事：
- 只翻 `name_en` 為空的；寫入＝`name_en` ＋ 側表 `source='machine'`（機器翻譯、待覆核）＋稽核；覆核走既有分頁（mark_reviewed）。
- 不覆蓋：外送期間名稱或英文名被改 → `changed`，不寫。
- 術語表只含「已覆核或人填」的正式詞彙，且名稱出現在這批文字裡；機器譯名在覆核前不當術語。
- 降級：開關關、額度用完、ai_service 錯誤 → HTTP 200、`ai_error` 分類、資料不動。
- 外部回應當不可信輸入：含漢字、空白、過長的譯名不寫（`invalid`）。
- 權限：analyst 以上；viewer 403；ids 與 sku_id 不可同給。
"""
from __future__ import annotations

import uuid

import pytest
from _translate_fakes import FakeClient, _rt, _u
from sqlalchemy import select

from ddm_v2.ai_integration.errors import AiServiceErrorKind
from ddm_v2.ai_integration.translate_runtime import reset_for_tests
from ddm_v2.models.v2.audit import WorkflowAuditLog
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.services.v2 import i18n_service
from ddm_v2.services.v2 import vocab_translation_service as svc

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _reset():
    reset_for_tests(None)
    yield
    reset_for_tests(None)


async def _vocab(db, name_zh: str, name_en: str | None = None, *, kind="object", aliases=None) -> WorkVocabItem:
    v = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=name_zh, name_en=name_en,
                      attributes={"aliases": aliases} if aliases else {})
    db.add(v)
    await db.flush()
    return v


async def _state(db, v: WorkVocabItem) -> str:
    await db.refresh(v)
    return (await svc.states_for(db, [v]))[v.id]


async def test_writes_machine_translation_with_side_row_and_audit(db_session):
    a = await _vocab(db_session, _u("機箱"))
    b = await _vocab(db_session, _u("料盤"))
    fake = FakeClient({a.name_zh: "Chassis", b.name_zh: "Tray"})
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id], runtime=_rt(fake))
    assert {t.name_en for t in out.translated} == {"Chassis", "Tray"} and out.ai_error is None and not out.skipped
    assert fake.calls[0][0] == "batch"
    await db_session.refresh(a)
    assert a.name_en == "Chassis" and await _state(db_session, a) == "machine"
    row = await i18n_service.get_review_state(db_session, "vocab_item", str(a.id), "name")
    assert row is not None and row.source == "machine" and row.translated_by == "ai_service:qwen2.5:7b:zh2en"
    assert row.note and "glossary_missing" in row.note  # 規則回報留在備註
    logs = (await db_session.execute(select(WorkflowAuditLog).where(
        WorkflowAuditLog.entity_id == a.id, WorkflowAuditLog.action == "name_en_machine_translate"))).scalars().all()
    assert len(logs) == 1 and logs[0].actor == "IE1"
    # 進英文覆核分頁的待審清單（機器翻譯、待覆核）
    pend = await i18n_service.pending_rows(db_session, entity_type="vocab_item")
    assert str(a.id) in {r.scope_key for r in pend}


async def test_single_item_uses_the_single_path(db_session):
    a = await _vocab(db_session, _u("機箱"))
    fake = FakeClient({a.name_zh: "Chassis"})
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(fake))
    assert fake.calls[0][0] == "single" and [t.name_en for t in out.translated] == ["Chassis"]


async def test_does_not_overwrite_existing_english_name(db_session):
    a = await _vocab(db_session, _u("機箱"), "Case")
    fake = FakeClient()
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(fake))
    assert not out.translated and fake.calls == []
    await db_session.refresh(a)
    assert a.name_en == "Case"


async def test_name_changed_while_waiting_is_not_overwritten(db_session):
    a = await _vocab(db_session, _u("機箱"))

    async def human_edits_meanwhile():
        a.name_en = "Human Case"
        await db_session.flush()

    fake = FakeClient({a.name_zh: "Chassis"}, hook=human_edits_meanwhile)
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(fake))
    assert [s.reason for s in out.skipped] == ["changed"] and not out.translated
    await db_session.refresh(a)
    assert a.name_en == "Human Case"
    assert await i18n_service.get_review_state(db_session, "vocab_item", str(a.id), "name") is None


async def test_glossary_has_only_reviewed_or_human_terms_that_appear_in_the_text(db_session):
    human = await _vocab(db_session, _u("電動起子"), "electric screwdriver")  # 人填（沒有側表列）
    machine = await _vocab(db_session, _u("機殼"), "Housing")
    await i18n_service.upsert_review_state(db_session, entity_type="vocab_item", scope_key=str(machine.id),
                                           field="name", source="machine", source_text=machine.name_zh,
                                           translated_by="ai", target_text="Housing")
    unrelated = await _vocab(db_session, _u("滑鼠"), "mouse")
    target = await _vocab(db_session, f"{human.name_zh}{machine.name_zh}套件")
    fake = FakeClient({target.name_zh: "Kit"})
    await svc.translate_missing_names(db_session, actor="IE1", ids=[target.id], runtime=_rt(fake))
    glossary = fake.calls[0][2]
    assert [g.zh for g in glossary] == [human.name_zh]  # 機器譯名未覆核不當術語；沒出現在文字裡的不送
    assert unrelated.name_zh not in [g.zh for g in glossary]
    # 人覆核之後，機器譯名才進術語表
    await i18n_service.upsert_review_state(db_session, entity_type="vocab_item", scope_key=str(machine.id),
                                           field="name", source="human", source_text=machine.name_zh,
                                           translated_by="ai", target_text="Housing", reviewed_by="IE2")
    target.name_en = None
    await db_session.flush()
    fake2 = FakeClient({target.name_zh: "Kit"})
    await svc.translate_missing_names(db_session, actor="IE1", ids=[target.id], runtime=_rt(fake2))
    assert {g.zh for g in fake2.calls[0][2]} == {human.name_zh, machine.name_zh}


def test_build_glossary_skips_conflicts_and_overlong_terms():
    t = svc._Term
    terms = [t("tray", "料盤", ()), t("Tray", "托盤", ()), t("box", "料盤", ()), t("x" * 49, "長", ()),
             t("case", "機箱", ("機殼", "料盤"))]
    g = svc.build_glossary(["料盤和托盤與機箱"], [x for x in terms if len(x.en) <= 48])
    ens = [e.en.casefold() for e in g]
    zhs = [z for e in g for z in (e.zh, *e.zh_aliases)]
    assert len(ens) == len(set(ens)) and len(zhs) == len(set(zhs))  # 英文（不分大小寫）與中文都不重複
    assert all(len(e.en) <= 48 for e in g) and "長" not in zhs
    assert next(e for e in g if e.en == "case").zh_aliases == ("機殼",)  # 別名撞到別條的 zh 就拿掉


@pytest.mark.parametrize("bad", ["機箱 case", "", "   ", "x" * 201, "Cаse", "=SUM(A1)", "+1 case", "@x", "e\u0301\u0301"])
async def test_untrustworthy_translation_is_not_written(db_session, bad):
    a = await _vocab(db_session, _u("機箱"))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id],
                                            runtime=_rt(FakeClient({a.name_zh: bad})))
    assert [s.reason for s in out.skipped] == ["invalid"]
    await db_session.refresh(a)
    assert a.name_en is None


async def test_trailing_period_is_dropped_and_failed_items_are_reported(db_session):
    a = await _vocab(db_session, _u("機箱"))
    b = await _vocab(db_session, _u("料盤"))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id],
                                            runtime=_rt(FakeClient({a.name_zh: "Chassis."})))
    assert [t.name_en for t in out.translated] == ["Chassis"] and [s.reason for s in out.skipped] == ["failed"]


# ═════════ 名稱本身是英文：翻成中文（Howard 2026-12-17） ═════════

async def test_english_name_moves_to_name_en_and_gets_a_machine_chinese_name(db_session):
    from ddm_v2.services.v2.vocab_candidate_service import names_of, normalize

    a = await _vocab(db_session, _u("SATA Cable "))
    original = a.name_zh.strip()
    fake = FakeClient({original: "SATA 線"})
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(fake))
    assert [(t.id, t.name_en, t.name_zh) for t in out.translated] == [(a.id, original, "SATA 線")]
    await db_session.refresh(a)
    assert (a.name_zh, a.name_en) == ("SATA 線", original)
    assert svc.zh_is_machine(a) and a.attributes[svc.ZH_MACHINE_KEY]["from_en"] == original
    assert normalize(original) in names_of(a), "之後同一個英文字仍對到這個詞彙"
    assert await _state(db_session, a) == "original", "英文名是原文，不是機器譯名"
    assert a.attributes[svc.ORIGIN_KEY] == "en"
    audit = (await db_session.execute(select(WorkflowAuditLog).where(
        WorkflowAuditLog.entity_id == a.id, WorkflowAuditLog.action == "name_zh_machine_translate"))).scalars().all()
    assert len(audit) == 1


async def test_english_name_whose_translation_has_no_chinese_only_fills_name_en(db_session):
    a = await _vocab(db_session, _u("K2X"))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id],
                                            runtime=_rt(FakeClient({a.name_zh: "K2X"})))
    assert [(t.name_en, t.name_zh) for t in out.translated] == [(a.name_zh, None)]
    await db_session.refresh(a)
    assert a.name_en == a.name_zh and not svc.zh_is_machine(a), "型號：中文名不動、不標機器翻譯"


async def test_name_without_letters_or_chinese_is_skipped_without_calling(db_session):
    a = await _vocab(db_session, f"{uuid.uuid4().int % 10**8}-01")
    fake = FakeClient()
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(fake))
    assert [s.reason for s in out.skipped] == ["no_text"] and fake.calls == []


async def test_english_tool_names_are_translated_because_name_en_stays_the_original(db_session):
    tool = await _vocab(db_session, _u("Screwdriver"), kind="tool")
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[tool.id],
                                            runtime=_rt(FakeClient({tool.name_zh: "起子"})))
    assert [t.id for t in out.translated] == [tool.id]
    await db_session.refresh(tool)
    assert tool.name_en == out.translated[0].name_en and tool.name_zh == "起子"


async def test_candidate_chinese_name_collision_is_not_written(db_session, client):
    sku_id = await _sku(db_session)
    taken = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh="線材", status="candidate", candidate_sku_id=sku_id)
    cand = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_u("Cable"), status="candidate", candidate_sku_id=sku_id)
    db_session.add_all([taken, cand])
    await db_session.flush()
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[cand.id],
                                            runtime=_rt(FakeClient({cand.name_zh: "線材"})))
    assert [s.reason for s in out.skipped] == ["zh_conflict"]
    await db_session.refresh(cand)
    assert cand.name_en is None and not svc.zh_is_machine(cand)


async def test_machine_chinese_names_are_not_used_as_glossary_terms(db_session):
    a = await _vocab(db_session, _u("Chassis"))
    await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(FakeClient({a.name_zh: "機箱甲"})))
    terms = await svc._reviewed_terms(db_session)  # noqa: SLF001
    assert a.id not in {t.zh for t in terms} and "機箱甲" not in {t.zh for t in terms}


async def test_editing_or_confirming_the_chinese_name_clears_the_machine_mark(client, db_session):
    a = await _vocab(db_session, _u("Bracket"))
    reset_for_tests(_rt(FakeClient({a.name_zh: "支架"})))
    r = await client.post("/api/v2/vocab/translate-names", json={"ids": [str(a.id)]})
    assert r.status_code == 200 and r.json()["translated"][0]["name_zh"] == "支架", r.text
    listed = (await client.get("/api/v2/vocab", params={"q": "支架"})).json()
    assert [x["name_zh_machine"] for x in listed if x["id"] == str(a.id)] == [True]
    # 只改英文名、或送回一樣的中文名：不算看過中文，標示保留
    p = await client.patch(f"/api/v2/vocab/{a.id}", json={"name_en": "Mounting bracket"})
    assert p.status_code == 200 and p.json()["name_en"] == "Mounting bracket" and p.json()["name_zh_machine"] is True
    p = await client.patch(f"/api/v2/vocab/{a.id}", json={"name_zh": "支架"})
    assert p.json()["name_zh_machine"] is True
    # 明確確認：清掉標示並留稽核；英文名仍是原文
    p = await client.patch(f"/api/v2/vocab/{a.id}", json={"confirm_name_zh": True})
    assert p.status_code == 200 and p.json()["name_zh_machine"] is False, p.text
    audit = (await db_session.execute(select(WorkflowAuditLog).where(
        WorkflowAuditLog.entity_id == a.id, WorkflowAuditLog.action == "name_zh_confirm"))).scalars().all()
    assert len(audit) == 1
    # 用英文也找得到
    found = (await client.get("/api/v2/vocab", params={"q": "Mounting"})).json()
    assert str(a.id) in {x["id"] for x in found}


async def test_editing_the_chinese_name_also_clears_the_mark(client, db_session):
    a = await _vocab(db_session, _u("Plate"))
    reset_for_tests(_rt(FakeClient({a.name_zh: "板件"})))
    await client.post("/api/v2/vocab/translate-names", json={"ids": [str(a.id)]})
    p = await client.patch(f"/api/v2/vocab/{a.id}", json={"name_zh": "金屬板"})
    assert p.status_code == 200 and p.json()["name_zh_machine"] is False and p.json()["name_zh"] == "金屬板"


async def test_invalid_chinese_output_is_skipped_and_formula_originals_are_not_moved(db_session):
    a = await _vocab(db_session, _u("Clip"))
    b = await _vocab(db_session, "=" + _u("cmd"))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id],
                                            runtime=_rt(FakeClient({a.name_zh: "=SUM(1)", b.name_zh: "命令"})))
    assert sorted(s.reason for s in out.skipped) == ["invalid", "invalid"]
    for v in (a, b):
        await db_session.refresh(v)
        assert v.name_en is None and not svc.zh_is_machine(v)


async def test_english_origin_items_are_not_in_the_english_review_queue(db_session):
    a = await _vocab(db_session, _u("Spacer"))
    await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(FakeClient({a.name_zh: "墊片"})))
    await db_session.flush()
    rows = await i18n_service.list_translatable_rows(db_session, entity_type="vocab_item")
    assert str(a.id) not in {r.scope_key for r in rows}, "英文名是原文：不進英文覆核"


async def test_candidates_are_recognised_by_their_english_original_after_translation(db_session, client):
    from ddm_v2.services.v2 import vocab_candidate_service as cand

    sku_id = await _sku(db_session)
    c = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_u("Riser"), status="candidate", candidate_sku_id=sku_id)
    db_session.add(c)
    await db_session.flush()
    original = c.name_zh
    await svc.translate_missing_names(db_session, actor="IE1", ids=[c.id], runtime=_rt(FakeClient({original: "轉接卡甲"})))
    again = await cand.resolve(db_session, sku_id=sku_id, kind="object", text=original, source="ai")
    assert again is not None and again.id == c.id, "下一句又寫同一個英文名：對到同一個候選，不另建"


async def test_machine_chinese_is_not_used_to_merge_and_not_recorded_as_alias(db_session, client):
    from ddm_v2.services.v2 import vocab_candidate_service as cand

    sku_id = await _sku(db_session)
    other = await _vocab(db_session, _u("機殼"))  # 正式詞彙：剛好和機器中文同名
    c = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_u("Shell"), status="candidate", candidate_sku_id=sku_id)
    db_session.add(c)
    await db_session.flush()
    await svc.translate_missing_names(db_session, actor="IE1", ids=[c.id], runtime=_rt(FakeClient({c.name_zh: other.name_zh})))
    await db_session.refresh(c)
    assert svc.zh_is_machine(c) and cand.normalize(other.name_zh) not in cand.identity_names(c)
    target = await _vocab(db_session, _u("外殼"))
    await cand.merge_into(db_session, c, target)
    await db_session.refresh(target)
    aliases = target.attributes.get("aliases") or []
    assert other.name_zh not in aliases, "機器中文不記成同義詞"
    assert c.name_en in aliases, "英文原名（不是譯文）記成同義詞"


async def _sku(db):
    from ddm_v2.models.v2.org import Product, Site, Sku

    site = Site(id=uuid.uuid4(), external_code=_u("S"), name_zh="S")
    db.add(site)
    await db.flush()
    prod = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db.add(prod)
    await db.flush()
    sku = Sku(id=uuid.uuid4(), product_id=prod.id, sku_code=_u("K"), name_zh="K")
    db.add(sku)
    await db.flush()
    return sku.id


@pytest.mark.parametrize("kind", [AiServiceErrorKind.UNREACHABLE, AiServiceErrorKind.TIMEOUT,
                                  AiServiceErrorKind.CONTRACT_MISMATCH])
async def test_ai_errors_degrade_without_touching_data(db_session, kind):
    a = await _vocab(db_session, _u("機箱"))
    b = await _vocab(db_session, _u("料盤"))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id],
                                            runtime=_rt(FakeClient(error=kind)))
    assert out.ai_error == kind.value and not out.translated and out.remaining == 2
    await db_session.refresh(a)
    assert a.name_en is None and await _state(db_session, a) == "missing"


async def test_a_batch_is_cut_to_the_remaining_quota_and_the_rest_is_reported(db_session):
    """每分鐘額度比一批小時（實際：每分鐘 30、一批 40）：只送額度內的，其餘回 remaining，不是整批被擋。"""
    a = await _vocab(db_session, _u("機箱"))
    b = await _vocab(db_session, _u("料盤"))
    fake = FakeClient({a.name_zh: "Chassis", b.name_zh: "Tray"})
    rt = _rt(fake, per_minute=1)
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id], runtime=rt)
    assert len(out.translated) == 1 and out.remaining == 1 and out.ai_error is None
    # 這一分鐘的額度用完：再按一次就回 quota_exceeded，而且不外送
    again = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id], runtime=rt)
    assert again.ai_error == "quota_exceeded" and len(fake.calls) == 1


async def test_disabled_runtime_reports_reason(db_session):
    a = await _vocab(db_session, _u("機箱"))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id])  # 預設環境：開關關
    assert out.ai_error == "disabled" and not out.translated


async def test_limit_leaves_the_rest_pending(db_session):
    vs = [await _vocab(db_session, _u("機箱")) for _ in range(3)]
    fake = FakeClient({v.name_zh: "Chassis" for v in vs})
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[v.id for v in vs], limit=2, runtime=_rt(fake))
    assert len(out.translated) == 2 and out.remaining == 1


async def test_candidates_of_a_sku_scope(db_session, client):
    from ddm_v2.models.v2.org import Product, Site, Sku

    site = Site(id=uuid.uuid4(), external_code=_u("S"), name_zh="S")
    db_session.add(site)
    await db_session.flush()
    prod = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(prod)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=prod.id, sku_code=_u("K"), name_zh="K")
    db_session.add(sku)
    await db_session.flush()
    other = await _vocab(db_session, _u("機箱"))  # 正式詞彙：不在 SKU 範圍
    cand = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_u("候選機箱"), status="candidate",
                         candidate_sku_id=sku.id, candidate_source="manual")
    db_session.add(cand)
    await db_session.flush()
    fake = FakeClient({cand.name_zh: "Candidate chassis"})
    out = await svc.translate_missing_names(db_session, actor="IE1", sku_id=sku.id, runtime=_rt(fake))
    assert [t.id for t in out.translated] == [cand.id]
    await db_session.refresh(other)
    assert other.name_en is None


# ═════════ 路由 ═════════

async def _viewer(client) -> dict:
    emp = f"UT_TR_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users", json={"employee_no": emp, "display_name": emp, "roles": []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


async def test_route_translates_and_list_shows_state(client, db_session):
    a = await _vocab(db_session, _u("機箱"))
    reset_for_tests(_rt(FakeClient({a.name_zh: "Chassis"})))
    r = await client.post("/api/v2/vocab/translate-names", json={"ids": [str(a.id)]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["translated"] == [{"id": str(a.id), "name_en": "Chassis", "name_zh": None}] and body["ai_error"] is None
    listed = (await client.get("/api/v2/vocab", params={"q": a.name_zh})).json()
    assert [(x["name_en"], x["name_en_state"]) for x in listed if x["id"] == str(a.id)] == [("Chassis", "machine")]
    # 覆核走既有分頁：標已覆核後狀態變 reviewed
    m = await client.post("/api/v2/i18n/review/mark-reviewed", json={
        "entity_type": "vocab_item", "scope_key": str(a.id), "field": "name"})
    assert m.status_code == 200, m.text
    listed = (await client.get("/api/v2/vocab", params={"q": a.name_zh})).json()
    assert [x["name_en_state"] for x in listed if x["id"] == str(a.id)] == ["reviewed"]


async def test_route_degrades_with_200_when_disabled(client, db_session):
    a = await _vocab(db_session, _u("機箱"))
    r = await client.post("/api/v2/vocab/translate-names", json={"ids": [str(a.id)]})
    assert r.status_code == 200 and r.json()["ai_error"] == "disabled" and r.json()["translated"] == []


async def test_route_rbac_and_validation(client, db_session):
    a = await _vocab(db_session, _u("機箱"))
    assert (await client.post("/api/v2/vocab/translate-names", json={"ids": [str(a.id)]},
                              headers=await _viewer(client))).status_code == 403
    both = await client.post("/api/v2/vocab/translate-names", json={"ids": [str(a.id)], "sku_id": str(uuid.uuid4())})
    assert both.status_code == 422
    assert (await client.post("/api/v2/vocab/translate-names", json={"ids": []})).status_code == 422
    assert (await client.post("/api/v2/vocab/translate-names", json={"sku_id": str(uuid.uuid4())})).status_code == 404


async def test_human_filled_name_is_unverified_not_machine_and_is_usable_as_glossary(db_session):
    human = await _vocab(db_session, _u("電動起子"), "electric screwdriver")
    assert await _state(db_session, human) == "unverified"
    assert svc.name_en_state(human.name_zh, human.name_en, None) == "unverified"


async def test_stale_reviewed_terms_are_not_used_in_the_glossary(db_session):
    term = await _vocab(db_session, _u("機殼"), "Housing")
    await i18n_service.upsert_review_state(db_session, entity_type="vocab_item", scope_key=str(term.id),
                                           field="name", source="human", source_text=term.name_zh,
                                           translated_by="ai", target_text="Housing", reviewed_by="IE2")
    assert await _state(db_session, term) == "reviewed"
    target = await _vocab(db_session, f"{term.name_zh}套件")
    fake = FakeClient({target.name_zh: "Kit"})
    await svc.translate_missing_names(db_session, actor="IE1", ids=[target.id], runtime=_rt(fake))
    assert [g.zh for g in fake.calls[0][2]] == [term.name_zh]
    term.name_en = "Casing"  # 覆核後有人改了英文名 → 過期
    await db_session.flush()
    assert await _state(db_session, term) == "stale"
    target.name_en = None
    await db_session.flush()
    fake2 = FakeClient({target.name_zh: "Kit"})
    await svc.translate_missing_names(db_session, actor="IE1", ids=[target.id], runtime=_rt(fake2))
    assert fake2.calls[0][2] == []


async def test_english_aliases_are_not_sent_as_zh_aliases(db_session):
    term = await _vocab(db_session, _u("機箱"), "chassis", aliases=["case", "外殼"])
    target = await _vocab(db_session, f"{term.name_zh}蓋")
    fake = FakeClient({target.name_zh: "Cover"})
    await svc.translate_missing_names(db_session, actor="IE1", ids=[target.id], runtime=_rt(fake))
    assert fake.calls[0][2][0].zh_aliases == ("外殼",)


async def test_tool_kind_is_not_translated(db_session):
    tool = await _vocab(db_session, _u("電動起子"), kind="tool")
    obj = await _vocab(db_session, _u("機箱"))
    fake = FakeClient({obj.name_zh: "Chassis", tool.name_zh: "Screwdriver"})
    explicit = await svc.translate_missing_names(db_session, actor="IE1", ids=[tool.id, obj.id], runtime=_rt(fake))
    assert [(s.id, s.reason) for s in explicit.skipped] == [(tool.id, "excluded")]
    assert [t.id for t in explicit.translated] == [obj.id]
    allv = await svc.translate_missing_names(db_session, actor="IE1", runtime=_rt(FakeClient()))
    assert tool.id not in {t.id for t in allv.translated}
    await db_session.refresh(tool)
    assert tool.name_en is None


async def test_failed_call_refunds_the_quota(db_session):
    a = await _vocab(db_session, _u("機箱"))
    rt = _rt(FakeClient({a.name_zh: "Chassis"}, error=AiServiceErrorKind.UNREACHABLE), per_minute=1)
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=rt)
    assert out.ai_error == "unreachable"
    rt.client.error = None  # type: ignore[union-attr]
    out2 = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=rt)
    assert out2.ai_error is None and len(out2.translated) == 1  # 第一次失敗沒吃掉額度


async def test_wrong_result_count_degrades_instead_of_500(db_session):
    a = await _vocab(db_session, _u("機箱"))
    b = await _vocab(db_session, _u("料盤"))

    class Short(FakeClient):
        async def translate_batch(self, items, **kw):
            res = await super().translate_batch(items, **kw)
            res.items.pop()
            return res

    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id, b.id],
                                            runtime=_rt(Short({a.name_zh: "Chassis", b.name_zh: "Tray"})))
    assert out.ai_error == "contract_mismatch" and not out.translated


async def test_merge_does_not_turn_an_unreviewed_machine_name_into_an_alias(db_session, client):
    from ddm_v2.models.v2.org import Product, Site, Sku

    site = Site(id=uuid.uuid4(), external_code=_u("S"), name_zh="S")
    db_session.add(site)
    await db_session.flush()
    prod = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db_session.add(prod)
    await db_session.flush()
    sku = Sku(id=uuid.uuid4(), product_id=prod.id, sku_code=_u("K"), name_zh="K")
    db_session.add(sku)
    await db_session.flush()
    target = await _vocab(db_session, _u("機箱"), "Chassis")
    cand = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_u("機殼"), status="candidate",
                         candidate_sku_id=sku.id, candidate_source="manual")
    db_session.add(cand)
    await db_session.flush()
    await svc.translate_missing_names(db_session, actor="IE1", ids=[cand.id],
                                      runtime=_rt(FakeClient({cand.name_zh: "Housing"})))
    await db_session.commit()
    r = await client.post(f"/api/v2/vocab/{cand.id}/merge", json={"into_vocab_id": str(target.id)})
    assert r.status_code == 200, r.text
    await db_session.refresh(target)
    aliases = (target.attributes or {}).get("aliases") or []
    assert cand.name_zh in aliases and "Housing" not in aliases


async def test_single_item_keeps_the_rule_report_in_the_note_and_a_failed_item_is_skipped(db_session):
    a = await _vocab(db_session, _u("機箱"))
    fake = FakeClient({a.name_zh: "Chassis"})
    fake.single_reports = {"unit_mapping_missing": ["3秒"], "simplified_chars": []}
    await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id], runtime=_rt(fake))
    row = await i18n_service.get_review_state(db_session, "vocab_item", str(a.id), "name")
    assert row is not None and row.note == "規則回報：unit_mapping_missing"
    b = await _vocab(db_session, _u("料盤"))
    bad = FakeClient()
    bad.single_fails = True
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[b.id], runtime=_rt(bad))
    assert [s.reason for s in out.skipped] == ["failed"] and out.ai_error is None


async def test_machine_chinese_name_is_converted_to_traditional(db_session):
    a = await _vocab(db_session, _u("Screw "))
    out = await svc.translate_missing_names(db_session, actor="IE1", ids=[a.id],
                                            runtime=_rt(FakeClient({a.name_zh.strip(): "螺丝。"})))
    assert [t.name_zh for t in out.translated] == ["螺絲"]
