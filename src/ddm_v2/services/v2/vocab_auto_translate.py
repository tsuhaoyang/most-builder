"""候選物件的英文名稱自動翻譯（ADR-040 D4「寫入時翻譯」，V5）。

候選物件（解析、手填、匯入建立的 `status='candidate'`）`name_en` 為空時，背景 worker 週期撈出來，
經 `vocab_translation_service.translate_missing_names` 翻譯：中文名翻成英文（標「機器翻譯、待覆核」，覆核走英文覆核分頁）；
名稱本身是英文的，原文移到英文名、中文名改成機器中文並標「中文：機器翻譯、待覆核」（Howard 2026-12-17，人在候選面板確認或修改）。

**為什麼是背景 worker、不在建立當下翻**：建立候選的路徑（解析、存檔、手填）都在使用者的請求交易裡，
外送 ai_service 要數秒到數十秒，不能讓存檔等翻譯；也不能讓翻譯失敗影響存檔。worker 以資料庫為準，重啟不漏。

**認領與退避**（多個程序同時跑也安全）：
- 每輪用 `FOR UPDATE SKIP LOCKED` 認領最多 `BATCH` 筆，把嘗試次數與時間記進 `attributes.auto_translate`
  （`{"attempts": n, "last": ISO 時間}`）後 commit，其他程序在退避時間內不會再挑到同一筆。
- 整次外送失敗（連不到、逾時、額度、熔斷…）：嘗試次數退回，只留退避時間，之後再試。
- 該筆本身失敗（譯文不合格、模型輸出不合規）：嘗試次數保留；滿 `MAX_ATTEMPTS` 就不再自動翻，留給人按「補英文名稱」。
- 寫入前 `translate_missing_names` 會鎖列重查，名稱或英文名在期間被改就不寫。

**不自動翻的**：正式詞彙（只翻候選）；工具（`EXCLUDED_KINDS`，LB tool_id；英文名的工具也不自動翻，留給人按「補翻譯名稱」）；已刪除、停用的。
**開關**：翻譯 runtime 不可用時整輪跳過、不認領（不消耗嘗試次數）。`DDM_AI_TRANSLATE_AUTO=0` 可關 worker。
稽核 actor 是固定的 `system:auto-translate`（額度另計）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, bindparam, or_, select, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ddm_v2.ai_integration.translate_runtime import TranslateRuntime, get_runtime_async
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.services.v2.vocab_translation_service import EXCLUDED_KINDS, translate_missing_names

logger = logging.getLogger(__name__)

ACTOR = "system:auto-translate"
BATCH = 20
MAX_ATTEMPTS = 3
BACKOFF = timedelta(minutes=10)
MIN_INTERVAL_S = 5.0
# 每日額度至少留這個比例給人按「補英文名稱」：剩餘低於它 worker 就停到隔天
RESERVED_DAILY_SHARE = 0.5
_KEY = "auto_translate"
REGISTER_EVERY = timedelta(minutes=5)
_last_register: float | None = None
# 只改 attributes 裡的 auto_translate 一個鍵（jsonb_set，原子），不整份覆寫：
# 外送期間同一列可能被合併（寫 merged_into）或加同義詞，不能用讀出來的舊 dict 蓋回去
_SET_STATE = text(
    "UPDATE work_vocab_items SET attributes = jsonb_set(COALESCE(attributes, '{}'::jsonb), '{auto_translate}', "
    "CAST(:state AS jsonb), true) WHERE id = :id"
).bindparams(bindparam("id", type_=UUID(as_uuid=True)), bindparam("state"))


def _state(v: WorkVocabItem) -> dict:
    s = (v.attributes or {}).get(_KEY)
    return s if isinstance(s, dict) else {}


async def _set_state(session: AsyncSession, vid: uuid.UUID, attempts: int, last: datetime) -> None:
    await session.execute(_SET_STATE, {"id": vid, "state": json.dumps({"attempts": attempts, "last": last.isoformat()})})


async def run_once(session: AsyncSession, *, runtime: TranslateRuntime | None = None,
                   now: datetime | None = None) -> int:
    """跑一輪：認領 → 翻譯 → 記錄。回傳寫入的筆數。呼叫端負責最後的 commit。"""
    rt = runtime or await get_runtime_async()
    if not rt.available or not _budget_ok(rt):
        return 0  # 不可用，或每日額度只剩一半（留給人工操作）
    # 只認領這一輪額度送得出去的筆數：認領會記一次嘗試，送不出去的不能白白耗掉嘗試次數
    quota_n = min(BATCH, rt.guard.available(ACTOR) if rt.guard is not None else BATCH)
    if quota_n <= 0:
        return 0
    t = now or datetime.now(timezone.utc)
    cutoff = (t - BACKOFF).isoformat()
    attempts = WorkVocabItem.attributes[_KEY]["attempts"].as_integer()
    last = WorkVocabItem.attributes[_KEY]["last"].as_string()
    rows = (await session.execute(
        select(WorkVocabItem).where(
            WorkVocabItem.status == "candidate", WorkVocabItem.name_en.is_(None),
            WorkVocabItem.deleted_at.is_(None), WorkVocabItem.is_active.is_(True),
            WorkVocabItem.kind.not_in(EXCLUDED_KINDS),
            or_(WorkVocabItem.attributes[_KEY].is_(None), and_(attempts < MAX_ATTEMPTS, last < cutoff)),
        ).order_by(WorkVocabItem.created_at, WorkVocabItem.id).limit(quota_n).with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)  # attributes 由原子 UPDATE 改，不能讀 identity map 的舊值
    )).scalars().all()
    if not rows:
        await session.rollback()
        return 0
    before = {v.id: int(_state(v).get("attempts") or 0) for v in rows}
    for vid, n in before.items():
        await _set_state(session, vid, n + 1, t)
    await session.commit()  # 認領生效，放掉列鎖；外送期間不持鎖
    ids = list(before)
    out = await translate_missing_names(session, actor=ACTOR, ids=ids, limit=quota_n, runtime=rt)
    if out.ai_error:
        # 整次沒送成（服務不可用、額度、熔斷…）：不算這幾筆的嘗試，退避後再試
        for vid, n in before.items():
            await _set_state(session, vid, n, t)
    # 外送摘要（不含名稱）：事後對帳哪些批次離開過本系統
    logger.warning("auto-translate: batch=%d translated=%d skipped=%d ai_error=%s",
                   len(ids), len(out.translated), len(out.skipped), out.ai_error or "-")
    return len(out.translated)


def _budget_ok(rt: TranslateRuntime) -> bool:
    return rt.guard is not None and rt.guard.daily_remaining() >= rt.guard.daily_budget * RESERVED_DAILY_SHARE


async def run_wi_text_once(session: AsyncSession, *, runtime: TranslateRuntime | None = None,
                           now: datetime | None = None) -> int:
    """WI 文字（作業名稱、子動作）：登記新出現的中文 → 翻一批待翻譯（`wi_text_translation_service`）。"""
    from ddm_v2.services.v2 import wi_text_translation_service as wt

    global _last_register
    rt = runtime or await get_runtime_async()
    if not rt.available or not _budget_ok(rt):
        return 0
    # 登記要掃全部工時表列：最多每 REGISTER_EVERY 一次（測試與明確傳 now 時每次都登記）
    mono = asyncio.get_running_loop().time()
    if now is not None or _last_register is None or mono - _last_register >= REGISTER_EVERY.total_seconds():
        _last_register = mono
        await wt.register_missing(session)
        await session.commit()
    res = await wt.translate_pending(session, runtime=rt, actor=ACTOR, now=now)
    if res.claimed:
        logger.warning("auto-translate wi_text: batch=%d translated=%d skipped=%d ai_error=%s",
                       res.claimed, res.translated, res.skipped, res.ai_error or "-")
    return res.translated


async def run_worker_loop(session_maker: async_sessionmaker[AsyncSession] | None = None, *,
                          interval_s: float = 30.0) -> None:
    """週期執行 `run_once`（候選物件名稱）與 `run_wi_text_once`（WI 文字）直到被 cancel。單輪例外只記錄，不讓 worker 死。"""
    if session_maker is None:
        from ddm_v2.database import get_session_maker

        session_maker = get_session_maker()
    interval_s = max(MIN_INTERVAL_S, interval_s)
    logger.warning("auto-translate worker 啟動：interval=%ss batch=%s（翻譯 runtime 可用時才會自動外送候選名稱與 WI 文字）",
                   interval_s, BATCH)
    while True:
        n = 0
        for part in (run_once, run_wi_text_once):  # 兩部分各自隔離：一邊持續失敗不拖垮另一邊
            try:
                async with session_maker() as session:
                    n += await part(session)
                    await session.commit()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  單輪失敗不能讓 worker 停擺
                # 只記例外類型：DB 例外的訊息可能帶 SQL 參數（作業內容）
                logger.error("auto-translate: %s failed (%s)", part.__name__, type(exc).__name__)
        if n:
            logger.info("auto-translate: %d texts translated", n)
            continue  # 還有積壓就立刻下一輪
        await asyncio.sleep(interval_s)


# 測試與維運用：查一個候選目前的自動翻譯狀態
def auto_state(v: WorkVocabItem) -> dict:
    return dict(_state(v))


__all__ = ["ACTOR", "BACKOFF", "BATCH", "MAX_ATTEMPTS", "auto_state", "run_once", "run_wi_text_once", "run_worker_loop"]
