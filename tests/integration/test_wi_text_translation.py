"""WI 文字（作業名稱、子動作）的英文翻譯記憶（ADR-040 D4，V5 第四刀）：真 DB；ai_service 用假 client。

鎖住的事：
- 登記：工時表列上含中文的 wi_group／sub_activity 去重登記成待翻譯；純英文、空值不登記；重跑不重複。
- 翻譯：認領待翻譯 → 寫 target_text ＋ 側表 machine；同一句只翻一次（多列、多份工時表共用）。
- 整次外送失敗不算嘗試；外送期間人先填了英文不蓋掉。
- 查詢：GET /worksheets/{id}/text-translations 回這份工時表用到的句子與狀態；英文覆核分頁看得到、可標已覆核。
- migration v2_0061 downgrade 有資料時拒絕。
"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from datetime import datetime, timezone

import pytest
from _translate_fakes import FakeClient, _rt, _u
from sqlalchemy import select, text

from ddm_v2.ai_integration.errors import AiServiceErrorKind
from ddm_v2.models.v2.i18n import WiTextTranslation
from ddm_v2.models.v2.worksheet import WiRow
from ddm_v2.services.v2 import i18n_service
from ddm_v2.services.v2 import vocab_auto_translate as auto
from ddm_v2.services.v2 import wi_text_translation_service as wt

pytestmark = pytest.mark.integration


async def _ws(db):
    from ddm_v2.models.v2.org import Product, Site, Sku
    from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
    from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
    from ddm_v2.services.v2.rule_set_service import get_active_rule_set

    site = Site(id=uuid.uuid4(), external_code=_u("S"), name_zh="S")
    db.add(site)
    await db.flush()
    prod = Product(id=uuid.uuid4(), site_id=site.id, name_zh="P")
    db.add(prod)
    await db.flush()
    sku = Sku(id=uuid.uuid4(), product_id=prod.id, sku_code=_u("K"), name_zh="K")
    db.add(sku)
    await db.flush()
    rs = await get_active_rule_set(db)
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status="draft", created_by="IEC141289")
    ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", default_rule_set_id=rs.id,
                       modeling_policy_version_id=MODELING_FACTORY_V1_ID, level_policy_version_id=LEVEL_FACTORY_V1_ID,
                       revision_no=1)
    db.add(pv)
    db.add(ws)
    await db.flush()
    return ws.id


async def _rows(db, ws_id, pairs):
    for i, (g, a) in enumerate(pairs, start=1):
        db.add(WiRow(id=uuid.uuid4(), worksheet_id=ws_id, seq_no=i, wi_group=g, sub_activity=a))
    await db.flush()


@pytest.fixture
async def only_mine(db_session):
    """測試庫可能已有別的工時表列：先全部登記，再標成用完嘗試，讓這裡只看到自己的。"""
    while await wt.register_missing(db_session):
        pass
    await db_session.execute(text(
        "UPDATE wi_text_translations SET auto_attempts = 99, auto_last_at = '2000-01-01' WHERE target_text IS NULL"))


async def _mem(db, s):
    return (await db.execute(select(WiTextTranslation).where(WiTextTranslation.source_text == s)
                             .execution_options(populate_existing=True))).scalar_one_or_none()


async def test_register_dedupes_and_picks_the_direction_by_the_source_language(db_session, only_mine):
    ws = await _ws(db_session)
    g = _u("拿取電動起子，鎖附兩顆螺絲")
    await _rows(db_session, ws, [(g, _u("鎖第一顆")), (g, None), ("Pick up the tray", None), (None, "  ")])
    n = await wt.register_missing(db_session)
    assert n >= 2
    assert await _mem(db_session, g) is not None
    # 英文原文登記成 en → zh（ADR-040 D4 追記二）
    en = await _mem(db_session, "Pick up the tray")
    assert en is not None and (en.source_lang, en.target_lang) == ("en", "zh")
    assert (await _mem(db_session, g)).target_lang == "en"
    assert await wt.register_missing(db_session) == 0 or await _mem(db_session, g) is not None  # 重跑不重複
    assert (await db_session.execute(select(WiTextTranslation).where(WiTextTranslation.source_text == g))).scalars().all().__len__() == 1


async def test_translates_once_for_all_rows_and_shows_in_review_tab(db_session, client, only_mine):
    ws = await _ws(db_session)
    g = _u("拿取機箱放到工作台")
    a = _u("雙手拿取")
    await _rows(db_session, ws, [(g, a), (g, a)])
    fake = FakeClient({g: "Take the chassis to the workbench", a: "Take with both hands"})
    assert await auto.run_wi_text_once(db_session, runtime=_rt(fake), now=datetime.now(timezone.utc)) == 2
    await db_session.commit()
    assert len(fake.calls) == 1 and sorted(fake.calls[0][1]) == sorted([g, a])
    m = await _mem(db_session, g)
    assert m.target_text == "Take the chassis to the workbench" and m.auto_attempts == 1
    st = await i18n_service.get_review_state(db_session, "wi_text", str(m.id), "text")
    assert st is not None and st.source == "machine"
    # 這份工時表的查詢
    r = await client.get(f"/api/v2/worksheets/{ws}/text-translations")
    assert r.status_code == 200, r.text
    got = {x["source_text"]: (x["target_text"], x["state"]) for x in r.json()}
    assert got[g] == ("Take the chassis to the workbench", "machine") and got[a][1] == "machine"
    # 英文覆核分頁：在待審清單、可標已覆核（順手改譯文）
    pend = await i18n_service.pending_rows(db_session, entity_type="wi_text")
    assert str(m.id) in {p.scope_key for p in pend}
    mr = await client.post("/api/v2/i18n/review/mark-reviewed", json={
        "entity_type": "wi_text", "scope_key": str(m.id), "field": "text",
        "target_en": "Move the chassis to the workbench"})
    assert mr.status_code == 200, mr.text
    got = {x["source_text"]: (x["target_text"], x["state"])
           for x in (await client.get(f"/api/v2/worksheets/{ws}/text-translations")).json()}
    assert got[g] == ("Move the chassis to the workbench", "reviewed")


async def test_whole_call_failure_does_not_count_an_attempt(db_session, only_mine):
    ws = await _ws(db_session)
    g = _u("目視檢查")
    await _rows(db_session, ws, [(g, None)])
    await auto.run_wi_text_once(db_session, runtime=_rt(FakeClient(error=AiServiceErrorKind.TIMEOUT)),
                               now=datetime.now(timezone.utc))
    await db_session.commit()
    m = await _mem(db_session, g)
    assert m.target_text is None and m.auto_attempts == 0 and m.auto_last_at is not None


async def test_human_translation_meanwhile_is_not_overwritten(db_session, only_mine):
    ws = await _ws(db_session)
    g = _u("按壓三秒")
    await _rows(db_session, ws, [(g, None)])
    await wt.register_missing(db_session)
    await db_session.commit()

    class HumanFirst(FakeClient):
        async def translate_batch(self, items, **kw):
            await db_session.execute(text("UPDATE wi_text_translations SET target_text = 'Press 3 s' "
                                          "WHERE source_text = :s"), {"s": g})
            return await super().translate_batch(items, **kw)

    res = await wt.translate_pending(db_session, runtime=_rt(HumanFirst({g: "Press for three seconds"})),
                                     actor="t")
    assert res.translated == 0 and res.skipped == 1
    assert (await _mem(db_session, g)).target_text == "Press 3 s"


async def test_route_404_for_unknown_worksheet(client):
    assert (await client.get(f"/api/v2/worksheets/{uuid.uuid4()}/text-translations")).status_code == 404


def _mig():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0061_wi_text_translations.py"
    spec = importlib.util.spec_from_file_location("_v2_0061", p)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


async def test_downgrade_blocker_counts_translation_memory(db_session):
    db_session.add(WiTextTranslation(id=uuid.uuid4(), source_text=_u("測試句")))
    await db_session.flush()
    n = (await db_session.execute(text(_mig().SQL_COUNT_BLOCKERS))).scalar_one()
    assert n >= 1


@pytest.mark.parametrize("bad", ["拿取 chassis", "=HYPERLINK(1)", "-x", "Cаse", "x" * 300])
async def test_human_translation_in_review_tab_is_cleaned_like_the_machine_one(db_session, client, only_mine, bad):
    ws = await _ws(db_session)
    g = _u("拿取機箱")
    await _rows(db_session, ws, [(g, None)])
    await wt.register_missing(db_session)
    await db_session.commit()
    m = await _mem(db_session, g)
    r = await client.post("/api/v2/i18n/review/mark-reviewed", json={
        "entity_type": "wi_text", "scope_key": str(m.id), "field": "text", "target_en": bad})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["detail"]["code"] == "I18N_REVIEW_TARGET_INVALID"
    ok = await client.post("/api/v2/i18n/review/mark-reviewed", json={
        "entity_type": "wi_text", "scope_key": str(m.id), "field": "text", "target_en": "  Take the  chassis "})
    assert ok.status_code == 200, ok.text
    assert (await _mem(db_session, g)).target_text == "Take the chassis"


def test_ratio_limit_blocks_runaway_output():
    assert wt.clean_human_en("Take the chassis", "拿取機箱") == "Take the chassis"
    assert wt.clean_human_en("word " * 30, "拿取機箱") is None
    assert wt.clean_human_en("Take\u202e the chassis", "拿取機箱") == "Take the chassis"  # bidi 控制字元剔除


async def _viewer(client) -> dict:
    emp = f"UT_WT_{uuid.uuid4().hex[:6]}"
    r = await client.post("/api/v2/admin/users", json={"employee_no": emp, "display_name": emp, "roles": []})
    assert r.status_code == 200, r.text
    return {"X-Username": emp}


async def test_viewer_cannot_read_others_draft_and_review_tab_filters_by_wi_text(db_session, client, only_mine):
    ws = await _ws(db_session)
    g = _u("拿取料盤")
    await _rows(db_session, ws, [(g, None)])
    await wt.register_missing(db_session)
    await db_session.commit()
    r = await client.get(f"/api/v2/worksheets/{ws}/text-translations", headers=await _viewer(client))
    assert r.status_code == 404  # Q2 改判（2026-12-29）：viewer 看不到別人的草稿
    r = await client.get(f"/api/v2/worksheets/{ws}/text-translations")
    assert r.status_code == 200 and r.json() == [{"source_text": g, "target_text": None, "state": "missing", "target_lang": "en"}]
    s = await client.get("/api/v2/i18n/review/summary", params={"entity_type": "wi_text"})
    assert s.status_code == 200, s.text
    p = await client.get("/api/v2/i18n/review/pending", params={"entity_type": "wi_text"})
    assert p.status_code == 200 and any(x["source_zh"] == g for x in p.json()), p.text


async def test_retired_worksheets_are_not_registered(db_session, only_mine):
    from ddm_v2.models.v2.worksheet import MostWorksheet

    ws = await _ws(db_session)
    g = _u("已退役句")
    await _rows(db_session, ws, [(g, None)])
    (await db_session.get(MostWorksheet, ws)).status = "retired"
    await db_session.flush()
    await wt.register_missing(db_session)
    assert await _mem(db_session, g) is None


async def test_scope_key_must_pair_wi_text_with_text(db_session, only_mine):
    ws = await _ws(db_session)
    g = _u("配對檢查")
    await _rows(db_session, ws, [(g, None)])
    await wt.register_missing(db_session)
    m = await _mem(db_session, g)
    assert await i18n_service._scope_key_exists(db_session, "wi_text", str(m.id), "text")
    assert not await i18n_service._scope_key_exists(db_session, "wi_text", str(m.id), "name")
    assert not await i18n_service._scope_key_exists(db_session, "vocab_item", str(m.id), "text")


async def test_budget_reserve_and_unverified_state(db_session, only_mine):
    ws = await _ws(db_session)
    g = _u("人填句")
    await _rows(db_session, ws, [(g, None)])
    rt = _rt(FakeClient({g: "Human"}), daily=10)
    rt.guard.charge("IE1", 6)  # type: ignore[union-attr]
    assert await auto.run_wi_text_once(db_session, runtime=rt, now=datetime.now(timezone.utc)) == 0
    await wt.register_missing(db_session)
    await db_session.execute(text("UPDATE wi_text_translations SET target_text = 'Hand typed' WHERE source_text = :s"),
                             {"s": g})
    assert (await wt.lookup(db_session, [g]))[g].state == "unverified"


# ═════════ 英文原文翻成中文（Howard 2026-12-17 選 A，ADR-040 D4 追記二） ═════════

async def test_english_wi_text_is_translated_to_chinese_and_reviewable(db_session, client, only_mine):
    ws = await _ws(db_session)
    g = "Place the sled on the scanner " + uuid.uuid4().hex[:4]
    await _rows(db_session, ws, [(g, None)])
    fake = FakeClient({g: "把滑軌放到掃描器上"})
    assert await auto.run_wi_text_once(db_session, runtime=_rt(fake), now=datetime.now(timezone.utc)) == 1
    await db_session.commit()
    m = await _mem(db_session, g)
    assert (m.target_text, m.target_lang) == ("把滑軌放到掃描器上", "zh")
    got = {x["source_text"]: x for x in (await client.get(f"/api/v2/worksheets/{ws}/text-translations")).json()}
    assert (got[g]["target_text"], got[g]["state"], got[g]["target_lang"]) == ("把滑軌放到掃描器上", "machine", "zh")
    pend = [p for p in (await client.get("/api/v2/i18n/review/pending", params={"entity_type": "wi_text"})).json()
            if p["scope_key"] == str(m.id)]
    assert pend and pend[0]["target_lang"] == "zh"
    # 人在覆核分頁改中文：走中文的清理（英文會被擋）
    bad = await client.post("/api/v2/i18n/review/mark-reviewed", json={
        "entity_type": "wi_text", "scope_key": str(m.id), "field": "text", "target_en": "Place it"})
    assert bad.status_code == 422 and bad.json()["error"]["detail"]["code"] == "I18N_REVIEW_TARGET_INVALID"
    ok = await client.post("/api/v2/i18n/review/mark-reviewed", json={
        "entity_type": "wi_text", "scope_key": str(m.id), "field": "text", "target_en": " 把滑軌放到條碼掃描器上 "})
    assert ok.status_code == 200, ok.text
    assert (await _mem(db_session, g)).target_text == "把滑軌放到條碼掃描器上"


async def test_codes_are_not_registered_and_echoed_output_is_kept_as_is(db_session, only_mine):
    ws = await _ws(db_session)
    code = "M3" + uuid.uuid4().hex[:2].upper().replace("A", "1")
    word = "PCB" + uuid.uuid4().hex[:6]
    await _rows(db_session, ws, [(code, "OK"), (word, None)])
    await wt.register_missing(db_session)
    assert await _mem(db_session, "OK") is None, "短代號不登記"
    fake = FakeClient({word: word})  # 模型照抄（縮寫、型號）
    await auto.run_wi_text_once(db_session, runtime=_rt(fake), now=datetime.now(timezone.utc))
    await db_session.commit()
    m = await _mem(db_session, word)
    assert m is not None and m.target_text == word, "照原文存：不需要中文，不卡在待翻譯"


def test_chinese_target_cleaning():
    assert wt.clean_human_zh("把機箱放到工作台", "Put the chassis on the bench") == "把機箱放到工作台"
    assert wt.clean_human_zh("放到工作台，鎖緊（兩顆）", "Put on bench") == "放到工作台，鎖緊（兩顆）", "全形標點保留"
    assert wt.clean_human_zh("ネジを締める", "Tighten the screw") is None, "假名不算中文"
    assert wt.clean_human_zh("M3 screw", "M3 screw") == "M3 screw", "照原文填回＝不需要中文"
    assert wt.clean_human_zh("Put it", "Put the chassis") is None, "必須含中文"
    assert wt.clean_human_zh("=放", "Put") is None, "公式開頭"
    assert wt.clean_human_zh("放" * 200, "Put") is None, "倍數上限"
    assert wt.target_lang_of("拿取機箱") == "en" and wt.target_lang_of("Pick up") == "zh"


def test_machine_chinese_is_traditional_and_has_no_trailing_punctuation():
    """Howard 2026-12-18：簡體轉台灣繁體、去句尾標點（句中的逗號、括號保留）；英文句子也去句尾標點。"""
    assert wt.clean_human_zh("黏贴于 K2X。", "Affix onto K2X", machine=True) == "黏貼於 K2X"
    assert wt.clean_human_zh("放到工作台，锁紧（两颗）！", "Put on bench", machine=True) == "放到工作台，鎖緊（兩顆）"
    assert wt.clean_human_zh("把托盘放到托架上", "Put the tray on the bracket", machine=True) == "把托盤放到托架上", "托不改成託"
    assert wt.clean_human_zh("黏贴于 K2X。", "Affix onto K2X") == "黏贴于 K2X", "人填的不改字，只去句尾標點"
    assert wt.clean_human_en("Take the chassis.", "拿取機箱。") == "Take the chassis"
