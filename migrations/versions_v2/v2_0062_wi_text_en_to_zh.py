"""v2_0062：WI 文字翻譯記憶加「英文 → 中文」方向（ADR-040 D4 追記二，Howard 2026-12-17 選 A）

工時表的作業名稱、子動作本身是英文（例：英文工單上傳）時，翻成繁體中文給中文使用者看。
`wi_text_translations` 原本只允許 zh → en；這裡放寬成 zh → en 或 en → zh，且來源與目標語言不得相同。
覆核仍走 `i18n_review_state`（`entity_type='wi_text'`、`scope_key`＝本表 id）：一列翻譯記憶一筆，方向看本表。

downgrade：有任何 en → zh 的翻譯記憶時拒絕（降回去會違反舊的 CHECK）。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v2_0062"
down_revision = "v2_0061"
branch_labels = None
depends_on = None

_T = "wi_text_translations"
SQL_COUNT_EN_SOURCE = "SELECT count(*) FROM wi_text_translations WHERE source_lang <> 'zh' OR target_lang <> 'en'"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_wi_text_translations_source_lang"), _T, type_="check")
    op.drop_constraint(op.f("ck_wi_text_translations_target_lang"), _T, type_="check")
    op.create_check_constraint(op.f("ck_wi_text_translations_source_lang"), _T, "source_lang IN ('zh','en')")
    op.create_check_constraint(op.f("ck_wi_text_translations_target_lang"), _T, "target_lang IN ('en','zh')")
    op.create_check_constraint(op.f("ck_wi_text_translations_direction"), _T, "source_lang <> target_lang")


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text(f"LOCK TABLE {_T} IN SHARE ROW EXCLUSIVE MODE"))
    n = bind.execute(sa.text(SQL_COUNT_EN_SOURCE)).scalar_one()
    if n:
        raise RuntimeError(f"v2_0062 downgrade refused: {n} en→zh WI text translation(s) exist; clear them first.")
    op.drop_constraint(op.f("ck_wi_text_translations_direction"), _T, type_="check")
    op.drop_constraint(op.f("ck_wi_text_translations_target_lang"), _T, type_="check")
    op.drop_constraint(op.f("ck_wi_text_translations_source_lang"), _T, type_="check")
    op.create_check_constraint(op.f("ck_wi_text_translations_source_lang"), _T, "source_lang IN ('zh')")
    op.create_check_constraint(op.f("ck_wi_text_translations_target_lang"), _T, "target_lang IN ('en')")
