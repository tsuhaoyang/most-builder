"""v2_0061：WI 文字的英文翻譯記憶（ADR-040 D4，V5 第四刀）

工時表列的「作業名稱」（`wi_rows.wi_group`，即 WI 語句）與「子動作」（`wi_rows.sub_activity`）只存輸入語言。
英文不加在 `wi_rows` 上，改用**翻譯記憶**：一段中文原文對應一份英文，同一句話在任何工時表都共用一份譯文、
也只要覆核一次。好處：存檔、複製、content_hash、匯出都不用改（`wi_rows` 不動），改了中文就自然對到另一筆。

- 新表 `wi_text_translations`：`source_text`（中文原文，1–2000 字，唯一）、`target_text`（英文，可空＝待翻譯）、
  自動翻譯的嘗試次數與時間。只放 zh → en（MOST 權威語言是 zh-TW）。
- 覆核狀態沿用 ADR-032 D5 的 `i18n_review_state`：新增 `entity_type='wi_text'`、`field='text'`（`scope_key`＝本表 id）。
- `workflow_audit_log.entity_type` 加 `wi_text`（覆核留痕）。

downgrade：有任何翻譯記憶或 wi_text 覆核列時拒絕。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "v2_0061"
down_revision = "v2_0060"
branch_labels = None
depends_on = None

_RS = "i18n_review_state"
_ET_CK = "ck_i18n_review_state_entity_type"
_FIELD_CK = "ck_i18n_review_state_field"
_ET_OLD = "entity_type IN ('rule_option','vocab_item','motion_template')"
_ET_NEW = "entity_type IN ('rule_option','vocab_item','motion_template','wi_text')"
_FIELD_OLD = "field IN ('label','sentence','name')"
_FIELD_NEW = "field IN ('label','sentence','name','text')"
# v2_0017 以 raw SQL 建表、CHECK 未具名：只能用 raw SQL 改（見 v2_0043）
_AUDIT_CK = "workflow_audit_log_entity_type_check"
_AUDIT_OLD = "entity_type IN ('process_version','motion_module','rule_set','motion_template','vocab_item')"
_AUDIT_NEW = "entity_type IN ('process_version','motion_module','rule_set','motion_template','vocab_item','wi_text')"
SQL_COUNT_BLOCKERS = (
    "SELECT (SELECT count(*) FROM wi_text_translations) "
    "+ (SELECT count(*) FROM i18n_review_state WHERE entity_type = 'wi_text') "
    "+ (SELECT count(*) FROM workflow_audit_log WHERE entity_type = 'wi_text')"
)


def upgrade() -> None:
    # CHECK 用短名：metadata 的 naming_convention 會補 `ck_wi_text_translations_` 前綴
    op.create_table(
        "wi_text_translations",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("source_lang", sa.Text(), nullable=False, server_default=sa.text("'zh'")),
        sa.Column("target_lang", sa.Text(), nullable=False, server_default=sa.text("'en'")),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("target_text", sa.Text(), nullable=True),
        sa.Column("auto_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("auto_last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint("source_lang IN ('zh')", name="source_lang"),
        sa.CheckConstraint("target_lang IN ('en')", name="target_lang"),
        sa.CheckConstraint("char_length(source_text) BETWEEN 1 AND 2000", name="source_len"),
        sa.CheckConstraint("target_text IS NULL OR char_length(target_text) BETWEEN 1 AND 4000", name="target_len"),
        sa.CheckConstraint("auto_attempts >= 0", name="attempts"),
        sa.UniqueConstraint("source_lang", "target_lang", "source_text", name="uq_wi_text_translations_source"),
    )
    op.create_index("ix_wi_text_translations_pending", "wi_text_translations", ["created_at"],
                    postgresql_where=sa.text("target_text IS NULL"))
    op.drop_constraint(_ET_CK, _RS, type_="check")
    op.create_check_constraint(_ET_CK, _RS, _ET_NEW)
    op.drop_constraint(_FIELD_CK, _RS, type_="check")
    op.create_check_constraint(_FIELD_CK, _RS, _FIELD_NEW)
    op.execute(sa.text(f"ALTER TABLE workflow_audit_log DROP CONSTRAINT {_AUDIT_CK}"))
    op.execute(sa.text(f"ALTER TABLE workflow_audit_log ADD CONSTRAINT {_AUDIT_CK} CHECK ({_AUDIT_NEW})"))


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text("LOCK TABLE wi_text_translations, i18n_review_state IN SHARE ROW EXCLUSIVE MODE"))
    n = bind.execute(sa.text(SQL_COUNT_BLOCKERS)).scalar_one()
    if n:
        raise RuntimeError(
            f"v2_0061 downgrade refused: {n} WI text translation(s), review row(s) or audit row(s) exist. "
            "Downgrading would lose them; clear them first."
        )
    op.execute(sa.text(f"ALTER TABLE workflow_audit_log DROP CONSTRAINT {_AUDIT_CK}"))
    op.execute(sa.text(f"ALTER TABLE workflow_audit_log ADD CONSTRAINT {_AUDIT_CK} CHECK ({_AUDIT_OLD})"))
    op.drop_constraint(_FIELD_CK, _RS, type_="check")
    op.create_check_constraint(_FIELD_CK, _RS, _FIELD_OLD)
    op.drop_constraint(_ET_CK, _RS, type_="check")
    op.create_check_constraint(_ET_CK, _RS, _ET_OLD)
    op.drop_index("ix_wi_text_translations_pending", table_name="wi_text_translations")
    op.drop_table("wi_text_translations")
