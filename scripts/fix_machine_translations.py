"""一次性整理已存的機器譯文（Howard 2026-12-18）：簡體轉台灣繁體、去句尾標點。

只動「機器翻譯、還沒人覆核」的譯文（WI 文字翻譯記憶的側表 source='machine'；詞彙中文名帶 name_zh_machine）。
人填或已覆核的不動。新寫入的譯文已在清理時處理，這支只補上線前已存的資料。冪等，可重跑。

    PYTHONPATH=src DATABASE_URL=... python scripts/fix_machine_translations.py [--apply]   # 不加 --apply 只列出會改什麼

正式庫跑 --apply 前先備份（`make db-backup`）。詞彙改名撞到同 SKU 同類的候選名稱時略過那一筆並列出。
"""
from __future__ import annotations

import asyncio
import sys

from sqlalchemy import Text, cast, select
from sqlalchemy.exc import IntegrityError

from ddm_v2.database import get_session_maker
from ddm_v2.models.v2.i18n import I18nReviewState, WiTextTranslation
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.services.v2 import i18n_service
from ddm_v2.services.v2 import wi_text_translation_service as wt
from ddm_v2.services.v2.vocab_candidate_service import zh_is_machine
from ddm_v2.services.v2.vocab_translation_service import _clean_zh


async def main(apply: bool) -> None:
    changed = 0
    async with get_session_maker()() as s:
        rows = (await s.execute(
            select(WiTextTranslation, I18nReviewState).join(
                I18nReviewState, (I18nReviewState.entity_type == "wi_text")
                & (I18nReviewState.scope_key == cast(WiTextTranslation.id, Text)) & (I18nReviewState.field == "text"))
            .where(WiTextTranslation.target_text.is_not(None), I18nReviewState.source == "machine")
        )).all()
        for w, st in rows:
            new = wt.clean_target(w.target_text, w.source_text, w.target_lang, machine=True)
            if new and new != w.target_text:
                changed += 1
                print(f"wi_text {w.target_lang}: {w.target_text!r} -> {new!r}")
                if apply:
                    w.target_text = new
                    await i18n_service.upsert_review_state(
                        s, entity_type="wi_text", scope_key=str(w.id), field="text", source="machine",
                        source_text=w.source_text, translated_by=st.translated_by, target_text=new, note=st.note)
        for v in (await s.execute(select(WorkVocabItem).where(WorkVocabItem.deleted_at.is_(None)))).scalars():
            if not zh_is_machine(v):
                continue
            new = _clean_zh(v.name_zh)
            if new and new != v.name_zh:
                changed += 1
                print(f"vocab {v.id}: {v.name_zh!r} -> {new!r}")
                if apply:
                    try:
                        async with s.begin_nested():
                            v.name_zh = new
                            await s.flush()
                    except IntegrityError:
                        await s.refresh(v)
                        changed -= 1
                        print(f"  略過（同 SKU 同類已有「{new}」）")
        if apply:
            await s.commit()
    print(f"{'已更新' if apply else '會更新'} {changed} 筆" + ("" if apply else "（加 --apply 才寫入）"))


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
