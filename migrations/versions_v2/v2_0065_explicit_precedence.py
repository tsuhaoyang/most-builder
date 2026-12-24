"""v2_0065: 明確前置圖（ADR-046，Howard 2026-12-22 核可）

工序關係不再由「排（level）」推導前置，改成每個動作（wi_row）直接存「要先做完哪些動作」。
純加法（ADR-011）：

1. 新表 `wi_row_predecessors`：一列一條線（wi_row_id 要等 pred_wi_row_id 做完）；
   index：`worksheet_id`、`pred_wi_row_id`（後者給刪列時 pred 端 CASCADE 反查用；PK 前綴只涵蓋 wi_row_id）。
   兩端都 CASCADE 到 `wi_rows`；工時表刪除時由 `worksheet_id` 一起清。
   整份存檔會「刪後以同 id 重建列」，線由服務層在刪列前取出、重建後寫回（見 worksheet_service.save_worksheet）。
2. `most_worksheets.precedence_mode`：`level`（舊，預設）｜`explicit`。既有資料全是 `level`，行為不變。
3. `most_worksheets.precedence_layout`：畫面位置 JSONB（可空），不計入 content_hash。

downgrade：刪欄、刪表（explicit 模式的線會消失；舊 level 欄位在轉成 explicit 時已被清掉，
回退前請先從備份還原）。

Revision ID: v2_0065
Revises: v2_0064
Create Date: 2026-12-24
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "v2_0065"
down_revision = "v2_0064"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wi_row_predecessors",
        sa.Column("worksheet_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("most_worksheets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("wi_row_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("wi_rows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pred_wi_row_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("wi_rows.id", ondelete="CASCADE"), nullable=False),
        sa.PrimaryKeyConstraint("wi_row_id", "pred_wi_row_id", name=op.f("pk_wi_row_predecessors")),
        sa.CheckConstraint("wi_row_id <> pred_wi_row_id", name=op.f("ck_wi_row_predecessors_no_self")),
    )
    op.create_index(op.f("ix_wi_row_predecessors_worksheet_id"), "wi_row_predecessors", ["worksheet_id"])
    # 刪列時 FK CASCADE 要用 pred 端反查，沒有這個 index 會對整張表做 seq scan
    op.create_index(op.f("ix_wi_row_predecessors_pred_wi_row_id"), "wi_row_predecessors", ["pred_wi_row_id"])
    op.add_column(
        "most_worksheets",
        sa.Column("precedence_mode", sa.Text(), nullable=False, server_default=sa.text("'level'")),
    )
    op.create_check_constraint(
        op.f("ck_most_worksheets_precedence_mode"), "most_worksheets", "precedence_mode IN ('level','explicit')"
    )
    op.add_column("most_worksheets", sa.Column("precedence_layout", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("most_worksheets", "precedence_layout")
    op.drop_constraint(op.f("ck_most_worksheets_precedence_mode"), "most_worksheets", type_="check")
    op.drop_column("most_worksheets", "precedence_mode")
    op.drop_index(op.f("ix_wi_row_predecessors_pred_wi_row_id"), table_name="wi_row_predecessors")
    op.drop_index(op.f("ix_wi_row_predecessors_worksheet_id"), table_name="wi_row_predecessors")
    op.drop_table("wi_row_predecessors")
