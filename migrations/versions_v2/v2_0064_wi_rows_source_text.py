"""v2_0064: wi_rows 加原話三欄（ADR-038 追記 2026-12-22，Howard 授權）

使用者上傳或輸入的一句話會被拆成多個動作；寫入工時表後原話消失，工作區與工時表看不出哪幾列同屬一句。
純加欄（ADR-011 加法演進），三欄都可空，既有列全為空，由 `scripts/backfill_wi_row_source_text.py` 回填：

1. `source_text`：上傳或輸入的原話（顯示用；寫入後不可改）。
2. `source_group_key`：同一句的分組鍵（取自草稿 `group_key`）。
3. `source_row_no`：上傳檔的列號（單句輸入與人工新增為空）。

三欄不計入 `content_hash`（原話是顯示資訊、不影響工時），所以加欄不會讓既有工時表的雜湊改變。

downgrade：直接刪三欄（資料可由來源草稿與匯入列重建）。

Revision ID: v2_0064
Revises: v2_0063
Create Date: 2026-12-22
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v2_0064"
down_revision = "v2_0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("wi_rows", sa.Column("source_text", sa.Text(), nullable=True))
    op.add_column("wi_rows", sa.Column("source_group_key", sa.Text(), nullable=True))
    op.add_column("wi_rows", sa.Column("source_row_no", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("wi_rows", "source_row_no")
    op.drop_column("wi_rows", "source_group_key")
    op.drop_column("wi_rows", "source_text")
