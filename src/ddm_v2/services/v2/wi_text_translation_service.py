"""WI 文字的英文翻譯記憶（ADR-040 D4，V5 第四刀）：作業名稱（`wi_rows.wi_group`，即 WI 語句）與子動作（`wi_rows.sub_activity`）。

**為什麼是翻譯記憶、不在 `wi_rows` 加英文欄**：同一句話會出現在很多列、很多份工時表（另存新檔、複製），
一句一份譯文、覆核一次就全部適用；`wi_rows` 不動，存檔、複製、content_hash、LB 匯出都不受影響。
改了中文就是另一句，舊譯文不會被誤用到新句子上。

流程（全部由背景 worker 執行，`vocab_auto_translate.run_worker_loop`）：
1. `register_missing`：把工時表列上含中文、還沒有記錄的文字登記成待翻譯（`target_text IS NULL`）。
2. `translate_pending`：認領待翻譯（SKIP LOCKED，嘗試次數與退避同候選物件），批次翻成英文，寫 `target_text`
   ＋覆核側表 `source='machine'`（`entity_type='wi_text'`）。覆核走英文覆核分頁（ADR-032），改譯文也在那裡。
3. `lookup`：畫面依中文原文查英文與狀態（`missing`｜`machine`｜`stale`｜`reviewed`）。

**權威語言是 zh-TW**：只做 zh → en；英文不回寫中文。譯文不進 TMU、不進 content_hash、不進 LB 匯出（這一刀）。
術語表沿用詞彙翻譯的判準（已覆核或人填的正式詞彙，且出現在這批文字裡）。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import Text, and_, cast, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind
from ddm_v2.ai_integration.translate import MAX_ITEMS, TranslateInputError, TranslateItem
from ddm_v2.ai_integration.translate_runtime import TranslateRuntime
from ddm_v2.models.v2.i18n import I18nReviewState, WiTextTranslation
from ddm_v2.services.v2 import i18n_service
from ddm_v2.services.v2.vocab_translation_service import (
    _CJK,
    _STATE_OF_STATUS,
    _clean_en,
    _report_note,
    _reviewed_terms,
    build_glossary,
)

logger = logging.getLogger(__name__)

ENTITY_TYPE = "wi_text"
FIELD = "text"
BATCH = 20
MAX_ATTEMPTS = 3
BACKOFF = timedelta(minutes=10)
MAX_SOURCE = 2000
MAX_TARGET = 4000
REGISTER_LIMIT = 500  # 每輪最多登記幾句（第一次上線時已有的工時表會分幾輪登記完）

# 草稿與已核准工時表（不含已退役）列上含中文的作業名稱與子動作（去重），還沒有翻譯記憶的。
# 中文判斷用 Postgres regex 的漢字區段；Python 端 `_CJK` 另含假名、韓文——那些文字在這裡不登記，
# 查詢端（`has_cjk`）挑出來也只是查不到，無害。
_REGISTER_SQL = text(
    """
    INSERT INTO wi_text_translations (id, source_text)
    SELECT gen_random_uuid(), t FROM (
        SELECT DISTINCT x AS t
        FROM wi_rows r JOIN most_worksheets ws ON ws.id = r.worksheet_id AND ws.status <> 'retired'
        CROSS JOIN LATERAL (VALUES (r.wi_group), (r.sub_activity)) v(x)
        WHERE x IS NOT NULL AND char_length(x) BETWEEN 1 AND :max_len
          AND x ~ '[一-鿿㐀-䶿]'
          AND NOT EXISTS (SELECT 1 FROM wi_text_translations w
                          WHERE w.source_lang = 'zh' AND w.target_lang = 'en' AND w.source_text = x)
        LIMIT :limit
    ) s
    ON CONFLICT (source_lang, target_lang, source_text) DO NOTHING
    """
)


async def register_missing(session: AsyncSession, *, limit: int = REGISTER_LIMIT) -> int:
    """登記待翻譯的文字。回傳新增筆數。呼叫端 commit。"""
    res = await session.execute(_REGISTER_SQL, {"max_len": MAX_SOURCE, "limit": limit})
    return int(res.rowcount or 0)


@dataclass(frozen=True)
class TextState:
    target_text: str | None
    state: str  # missing｜machine｜stale｜reviewed


async def lookup(session: AsyncSession, texts: list[str]) -> dict[str, TextState]:
    """中文原文 → 英文與狀態。沒有記錄的不回（呼叫端當「還沒登記」）。"""
    wanted = sorted({t for t in texts if t and len(t) <= MAX_SOURCE})
    if not wanted:
        return {}
    rows = (await session.execute(
        select(WiTextTranslation, I18nReviewState)
        .outerjoin(I18nReviewState, (I18nReviewState.entity_type == ENTITY_TYPE)
                   & (I18nReviewState.scope_key == cast(WiTextTranslation.id, Text))
                   & (I18nReviewState.field == FIELD) & (I18nReviewState.locale == "en"))
        .where(WiTextTranslation.source_lang == "zh", WiTextTranslation.target_lang == "en",
               WiTextTranslation.source_text.in_(wanted))
    )).all()
    out: dict[str, TextState] = {}
    for w, st in rows:
        status = i18n_service.classify(w.source_text, w.target_text, st.source if st else None,
                                       st.source_sha256 if st else None, st.target_sha256 if st else None)
        # 沒有側表列但有英文（理論上只有人直接改 DB）：當未覆核
        state = "unverified" if (status == "unreviewed" and st is None) else _STATE_OF_STATUS[status]
        out[w.source_text] = TextState(w.target_text, state)
    return out


@dataclass
class PassResult:
    claimed: int = 0
    translated: int = 0
    skipped: int = 0
    ai_error: str | None = None


async def translate_pending(session: AsyncSession, *, runtime: TranslateRuntime, actor: str,
                            now: datetime | None = None) -> PassResult:
    """認領待翻譯 → 批次翻 → 寫入。呼叫端負責最後的 commit。runtime 必須可用（呼叫端先檢查）。"""
    assert runtime.client is not None and runtime.guard is not None
    out = PassResult()
    t = now or datetime.now(timezone.utc)
    n = min(BATCH, MAX_ITEMS, runtime.guard.available(actor))  # 只認領額度送得出去的
    if n <= 0:
        return out
    rows = (await session.execute(
        select(WiTextTranslation).where(
            WiTextTranslation.target_text.is_(None),
            or_(WiTextTranslation.auto_last_at.is_(None),
                and_(WiTextTranslation.auto_attempts < MAX_ATTEMPTS, WiTextTranslation.auto_last_at < t - BACKOFF)),
        ).order_by(WiTextTranslation.created_at, WiTextTranslation.id).limit(n)
        .with_for_update(skip_locked=True).execution_options(populate_existing=True)
    )).scalars().all()
    if not rows:
        await session.rollback()
        return out
    claimed = [(w.id, w.source_text, w.auto_attempts) for w in rows]
    out.claimed = len(claimed)
    await session.execute(update(WiTextTranslation).where(WiTextTranslation.id.in_([c[0] for c in claimed]))
                          .values(auto_attempts=WiTextTranslation.auto_attempts + 1, auto_last_at=t))
    terms = await _reviewed_terms(session)
    glossary = build_glossary([c[1] for c in claimed], terms)
    await session.commit()  # 認領生效、放掉列鎖；外送期間不持鎖
    receipt = None
    try:
        receipt = runtime.guard.charge(actor, len(claimed))
        batch = await runtime.client.translate_batch(
            [TranslateItem(str(i), c[1], "zh", "en") for i, c in enumerate(claimed)], glossary=glossary,
            key_namespace="wi-text", max_wait_s=90.0, lock_wait_s=10.0)
        if len(batch.items) != len(claimed):
            raise AiServiceError(AiServiceErrorKind.CONTRACT_MISMATCH)
    except (AiServiceError, TranslateInputError) as err:
        if receipt is not None:
            runtime.guard.refund(receipt)
        if isinstance(err, AiServiceError):
            out.ai_error = err.kind.value
            # 服務面的整次失敗：嘗試次數退回，只留退避時間
            await session.execute(update(WiTextTranslation).where(WiTextTranslation.id.in_([c[0] for c in claimed]))
                                  .values(auto_attempts=WiTextTranslation.auto_attempts - 1))
        else:
            # MOST 端組出不合規的輸入（確定性錯誤）：保留嘗試次數，滿 MAX_ATTEMPTS 就不再挑，不擋後面的句子
            logger.error("wi_text translation: invalid input built by MOST (bug)")
            out.ai_error = "internal_error"
        return out
    except BaseException:
        if receipt is not None:
            runtime.guard.refund(receipt)
        raise
    for (wid, src, _n), r in zip(claimed, batch.items, strict=True):
        en = (_clean_en(r.translation, src, max_len=MAX_TARGET, sentence=True)
              if r.status == "ok" and r.translation else None)
        if en is not None and not _ratio_ok(en, src):
            en = None
        if en is None or not await _write(session, wid, src, en, r.model_served, r.prompt_version,
                                          _report_note(r.reports)):
            out.skipped += 1
            continue
        out.translated += 1
    return out


async def _write(session: AsyncSession, wid: uuid.UUID, src: str, en: str, model: str | None,
                 prompt_version: str | None, note: str | None) -> bool:
    """鎖列重查（仍是待翻譯）才寫：人在覆核分頁先填了英文就不蓋掉。"""
    w = (await session.execute(select(WiTextTranslation).where(WiTextTranslation.id == wid).with_for_update()
                               .execution_options(populate_existing=True))).scalar_one_or_none()
    if w is None or w.target_text is not None or w.source_text != src:
        return False
    w.target_text = en
    w.updated_at = datetime.now(timezone.utc)
    by = "ai_service:" + ":".join(x for x in (model, prompt_version) if x)
    await i18n_service.upsert_review_state(
        session, entity_type=ENTITY_TYPE, scope_key=str(wid), field=FIELD, source="machine",
        source_text=src, translated_by=by[:200], target_text=en, note=note)
    await session.flush()
    return True


def _ratio_ok(en: str, src: str) -> bool:
    """譯文長度不超過原文的 6 倍再加 40 字：擋被誘導出的長篇輸出（中翻英一般 1.5–4 倍）。"""
    return len(en) <= len(src) * 6 + 40


def clean_human_en(raw: str, src: str) -> str | None:
    """人在英文覆核分頁輸入的 WI 文字譯文：與自動翻譯同一套清理；不合格回 None。"""
    en = _clean_en(raw, src, max_len=MAX_TARGET, sentence=True)
    return en if en is not None and _ratio_ok(en, src) else None


def has_cjk(s: str | None) -> bool:
    return bool(s) and bool(_CJK.search(s or ""))
