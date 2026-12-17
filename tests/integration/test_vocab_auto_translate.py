"""候選物件英文名自動翻譯 worker（ADR-040 D4「寫入時翻譯」，V5）：真 DB；ai_service 用假 client。

鎖住的事：
- 只挑 `status='candidate'`、`name_en` 為空、未刪除、啟用、不是工具的；正式詞彙不自動翻。
- 認領時記嘗試次數與時間；退避時間內不再挑；滿 MAX_ATTEMPTS 不再自動翻。
- 整次外送失敗（ai_error）：嘗試次數退回、只留退避時間。
- runtime 不可用：整輪跳過、不認領。
- 寫入帶 actor `system:auto-translate`，狀態是機器翻譯待覆核。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from _translate_fakes import FakeClient, _rt, _u
from sqlalchemy import select

from ddm_v2.ai_integration.errors import AiServiceErrorKind
from ddm_v2.ai_integration.translate_runtime import TranslateRuntime
from ddm_v2.models.v2.audit import WorkflowAuditLog
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.services.v2 import vocab_auto_translate as auto
from ddm_v2.services.v2 import vocab_translation_service as svc

pytestmark = pytest.mark.integration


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


async def _cand(db, sku_id, name, *, kind="object"):
    v = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=name, status="candidate", candidate_sku_id=sku_id,
                      candidate_source="ai")
    db.add(v)
    await db.flush()
    return v


@pytest.fixture
async def only_mine(db_session):
    """測試庫可能已有別的候選；先把它們標成「已用完嘗試」，讓這裡只看到自己建的。"""
    others = (await db_session.execute(select(WorkVocabItem).where(
        WorkVocabItem.status == "candidate", WorkVocabItem.name_en.is_(None)))).scalars().all()
    for v in others:
        v.attributes = {**(v.attributes or {}), "auto_translate": {"attempts": 99, "last": "2000-01-01T00:00:00+00:00"}}
    await db_session.flush()


async def test_translates_candidates_only_and_records_the_attempt(db_session, only_mine):
    sku = await _sku(db_session)
    a = await _cand(db_session, sku, _u("機箱"))
    tool = await _cand(db_session, sku, _u("起子"), kind="tool")
    active = WorkVocabItem(id=uuid.uuid4(), kind="object", name_zh=_u("料盤"))
    db_session.add(active)
    await db_session.flush()
    fake = FakeClient({a.name_zh: "Chassis", tool.name_zh: "Driver", active.name_zh: "Tray"})
    n = await auto.run_once(db_session, runtime=_rt(fake))
    await db_session.commit()
    assert n == 1
    for v in (a, tool, active):
        await db_session.refresh(v)
    assert a.name_en == "Chassis" and tool.name_en is None and active.name_en is None
    assert auto.auto_state(a)["attempts"] == 1
    assert (await svc.states_for(db_session, [a]))[a.id] == "machine"
    log = (await db_session.execute(select(WorkflowAuditLog).where(
        WorkflowAuditLog.entity_id == a.id, WorkflowAuditLog.action == "name_en_machine_translate"))).scalar_one()
    assert log.actor == auto.ACTOR
    # 寫好的不會再被挑
    assert await auto.run_once(db_session, runtime=_rt(FakeClient())) == 0


async def test_failed_item_backs_off_then_stops_after_max_attempts(db_session, only_mine):
    sku = await _sku(db_session)
    a = await _cand(db_session, sku, _u("機箱"))
    aid = a.id
    bad = FakeClient({a.name_zh: "機箱 bad"})  # 含漢字 → invalid
    t0 = datetime.now(timezone.utc)
    await auto.run_once(db_session, runtime=_rt(bad), now=t0)
    await db_session.commit()
    assert len(bad.calls) == 1
    await auto.run_once(db_session, runtime=_rt(bad), now=t0 + timedelta(minutes=1))  # 退避中
    assert len(bad.calls) == 1
    for i in range(2, 6):
        await auto.run_once(db_session, runtime=_rt(bad), now=t0 + auto.BACKOFF * i + timedelta(seconds=i))
        await db_session.commit()
    assert len(bad.calls) == auto.MAX_ATTEMPTS
    db_session.expire_all()
    a = (await db_session.execute(select(WorkVocabItem).where(WorkVocabItem.id == aid))).scalar_one()
    assert auto.auto_state(a)["attempts"] == auto.MAX_ATTEMPTS and a.name_en is None


async def test_whole_call_failure_does_not_count_an_attempt(db_session, only_mine):
    sku = await _sku(db_session)
    a = await _cand(db_session, sku, _u("機箱"))
    await auto.run_once(db_session, runtime=_rt(FakeClient(error=AiServiceErrorKind.UNREACHABLE)))
    await db_session.commit()
    await db_session.refresh(a)
    assert auto.auto_state(a)["attempts"] == 0 and a.name_en is None


async def test_unavailable_runtime_skips_without_claiming(db_session, only_mine):
    sku = await _sku(db_session)
    a = await _cand(db_session, sku, _u("機箱"))
    off = TranslateRuntime(client=None, guard=None, enabled=False, available=False)
    assert await auto.run_once(db_session, runtime=off) == 0
    await db_session.refresh(a)
    assert auto.auto_state(a) == {}


async def test_candidates_created_by_parse_are_picked_up(db_session, only_mine):
    from ddm_v2.services.v2.vocab_candidate_service import resolve

    sku = await _sku(db_session)
    item = await resolve(db_session, sku_id=sku, kind="from", text=_u("料盒"), source="ai")
    assert item is not None and item.status == "candidate"
    fake = FakeClient({item.name_zh: "Parts bin"})
    assert await auto.run_once(db_session, runtime=_rt(fake)) == 1


async def test_revert_does_not_overwrite_a_merge_done_while_sending(db_session, only_mine):
    """外送期間候選被合併（attributes 多了 merged_into）：整次失敗退回嘗試時只改 auto_translate 一個鍵。"""
    from sqlalchemy import text

    sku = await _sku(db_session)
    aid = (await _cand(db_session, sku, _u("機箱"))).id

    class MergedMeanwhile(FakeClient):
        async def translate(self, txt, **kw):
            await db_session.execute(text(
                "UPDATE work_vocab_items SET attributes = attributes || '{\"merged_into\": \"x\"}'::jsonb WHERE id = :id"
            ), {"id": aid})
            return await super().translate(txt, **kw)

    await auto.run_once(db_session, runtime=_rt(MergedMeanwhile(error=AiServiceErrorKind.UNREACHABLE)))
    await db_session.commit()
    v = (await db_session.execute(select(WorkVocabItem).where(WorkVocabItem.id == aid)
                                  .execution_options(populate_existing=True))).scalar_one()
    assert v.attributes.get("merged_into") == "x" and auto.auto_state(v)["attempts"] == 0


async def test_worker_leaves_half_of_the_daily_budget_for_people(db_session, only_mine):
    sku = await _sku(db_session)
    await _cand(db_session, sku, _u("機箱"))
    rt = _rt(FakeClient(), daily=10)
    rt.guard.charge("IE1", 6)  # type: ignore[union-attr]  # 剩 4 < 一半
    assert await auto.run_once(db_session, runtime=rt) == 0


async def test_claims_only_what_the_quota_can_send_so_unsent_items_keep_their_attempts(db_session, only_mine):
    sku = await _sku(db_session)
    cands = [await _cand(db_session, sku, _u(f"機箱{i}")) for i in range(3)]
    fake = FakeClient({c.name_zh: f"Chassis {i}" for i, c in enumerate(cands)})
    rt = _rt(fake, per_minute=2)
    assert await auto.run_once(db_session, runtime=rt) == 2
    await db_session.commit()
    for c in cands:
        await db_session.refresh(c)
    unsent = [c for c in cands if c.name_en is None]
    assert len(unsent) == 1 and "auto_translate" not in (unsent[0].attributes or {}), "沒送出的不記嘗試"
    assert await auto.run_once(db_session, runtime=rt) == 0, "這一分鐘額度用完：不認領"
