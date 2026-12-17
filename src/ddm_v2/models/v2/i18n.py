"""i18n 覆核狀態側表（ADR-032 D5）。

只存「關於譯文的事實」，不存譯文本身——譯文留在原欄（`label_en` / `name_en`），
理由見 ADR-032 D5「為什麼譯文不搬進側表」與 v2_0040 migration 檔頭。

`scope_key` 的設計是本表的重點，不是細節（D5）：
- entity_type='rule_option' → `'{parameter}:{option_code}'`（例 'g:g_grasp'），
  **刻意不含 rule_set_id**——`replace_children` 每次存草稿會刪除並重建子表列，
  主鍵會換；且英文譯文的正確性不隨 TMU 版本而變。
- entity_type∈{'vocab_item','motion_template'} → 該列 id 的字串（主數據無 clone
  行為，id 穩定）。

`source_sha256`：翻譯當下「中文來源字串」正規化後（`ddm_v2.nlp.normalization.normalize`）
的 sha256，與 gold review 的 `norm_sha256` 手法同構——中文來源變了、英文還沒
跟上即視為過期（stale），見 `services/v2/i18n_service.py`。

`target_sha256`（v2_0043，ADR-032 D6 末尾 park 的設計題）：與 `source_sha256` 對稱，
記「**覆核當下的英文譯文**」的 sha256（同一支 `norm_sha256`）。沒有它，「覆核完之後
有人改了 `label_en`」讀取端看不出來，那條英文會一直顯示已覆核。**既有列一律 NULL**
＝沒有基準可比較 → 不算「變了」（比照 `source_changed` 對 `review_sha256 is None`
的既有處理，D6 L3）。

`assigned_to`／`assigned_at`（v2_0043）：D6 驗收定義的「每條**可指派**」。為了讓
「還沒有譯文的列」也能被指派，`source` 值域同批加入 `'untranslated'`——舊值域三個值
都是在描述「譯文從哪來」，對一條還沒有譯文的列填任何一個都是謊（理由全文見 v2_0043
migration 檔頭）。
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from ddm_v2.models.v2.base import Base, uuid_pk

ENTITY_TYPES = ("rule_option", "vocab_item", "motion_template", "wi_text")
FIELDS = ("label", "sentence", "name", "text")
LOCALES = ("en",)
# `untranslated`＝側表列只為記指派而存在，尚無譯文（v2_0043；見 migration 檔頭）。
SOURCES = ("machine", "human", "legacy_seed", "untranslated")

_ENTITY_TYPE_CK = "entity_type IN ('rule_option','vocab_item','motion_template','wi_text')"
_FIELD_CK = "field IN ('label','sentence','name','text')"
_LOCALE_CK = "locale IN ('en')"
_SOURCE_CK = "source IN ('machine','human','legacy_seed','untranslated')"
# D5：`reviewed_by` 在 `source='human'` 時必填——DB CHECK 承擔（見 v2_0040 檔頭：
# 這個不變式必須對任何寫入路徑成立，不只是走過某一支 service 函式的呼叫）。
_REVIEWED_BY_CK = "(source <> 'human') OR (reviewed_by IS NOT NULL)"


class I18nReviewState(Base):
    """`i18n_review_state` 表。"""

    __tablename__ = "i18n_review_state"

    id: Mapped[UUID] = uuid_pk()
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    scope_key: Mapped[str] = mapped_column(Text, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    locale: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    translated_by: Mapped[str | None] = mapped_column(Text)
    translated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 覆核當下的英文譯文 sha256（v2_0043）；NULL＝從未覆核過，沒有基準可比較。
    target_sha256: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[str | None] = mapped_column(Text)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint(
            "entity_type", "scope_key", "field", "locale",
            name="uq_i18n_review_state_entity_type_scope_key_field_locale",
        ),
        CheckConstraint(_ENTITY_TYPE_CK, name="entity_type"),
        CheckConstraint(_FIELD_CK, name="field"),
        CheckConstraint(_LOCALE_CK, name="locale"),
        CheckConstraint(_SOURCE_CK, name="source"),
        CheckConstraint(_REVIEWED_BY_CK, name="reviewed_by_required_for_human"),
        Index("ix_i18n_review_state_entity_type", "entity_type"),
    )


class WiTextTranslation(Base):
    """`wi_text_translations`：WI 文字（作業名稱、子動作）的翻譯記憶（v2_0061；ADR-040 D4 V5）。

    一段中文原文一筆；`target_text` 為空＝待翻譯。覆核狀態在 `i18n_review_state`（`entity_type='wi_text'`、
    `field='text'`、`scope_key`＝本表 id）。原文不可改（改了中文就是另一筆）。"""

    __tablename__ = "wi_text_translations"

    id: Mapped[UUID] = uuid_pk()
    source_lang: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'zh'"))
    target_lang: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'en'"))
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    target_text: Mapped[str | None] = mapped_column(Text)
    auto_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    auto_last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))

    __table_args__ = (
        # v2_0062：加 en → zh（英文 WI 文字翻成中文；ADR-040 D4 追記二）
        CheckConstraint("source_lang IN ('zh','en')", name="source_lang"),
        CheckConstraint("target_lang IN ('en','zh')", name="target_lang"),
        CheckConstraint("source_lang <> target_lang", name="direction"),
        CheckConstraint("char_length(source_text) BETWEEN 1 AND 2000", name="source_len"),
        CheckConstraint("target_text IS NULL OR char_length(target_text) BETWEEN 1 AND 4000", name="target_len"),
        CheckConstraint("auto_attempts >= 0", name="attempts"),
        UniqueConstraint("source_lang", "target_lang", "source_text", name="uq_wi_text_translations_source"),
        Index("ix_wi_text_translations_pending", "created_at", postgresql_where=text("target_text IS NULL")),
    )
