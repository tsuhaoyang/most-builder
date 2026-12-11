"""v2_0057：候選物件與元件欄（ADR-040 D2，V2）

- `work_vocab_items` 加：
  - `status`：`active`（正式主數據，預設）｜`candidate`（候選，只屬於某個 SKU）
  - `candidate_sku_id`：候選物件屬於哪個 SKU（`status='candidate'` 時必填，正式時為空）
  - `candidate_source`：候選怎麼來的（`ai`｜`ai_inferred`｜`rule`｜`manual`｜`import`）；升格後保留
  - `promoted_at`／`promoted_by`：核准時升格成主數據的時間與人
- `wi_rows.component_vocab_id`：元件（目標物身上被操作的部位），可空。

既有詞彙全部是 `active`，行為不變。

downgrade：還有候選物件、任何列填了元件、或有詞彙記著升格紀錄時拒絕（會遺失資料）。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "v2_0057"
down_revision = "v2_0056"
branch_labels = None
depends_on = None

SQL_COUNT_BLOCKERS = (
    "SELECT (SELECT count(*) FROM work_vocab_items WHERE status <> 'active' OR promoted_at IS NOT NULL "
    "        OR candidate_source IS NOT NULL) "
    "     + (SELECT count(*) FROM wi_rows WHERE component_vocab_id IS NOT NULL)"
)


def upgrade() -> None:
    op.add_column("work_vocab_items", sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")))
    op.add_column("work_vocab_items", sa.Column(
        "candidate_sku_id", PG_UUID(as_uuid=True), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=True))
    op.add_column("work_vocab_items", sa.Column("candidate_source", sa.Text(), nullable=True))
    op.add_column("work_vocab_items", sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("work_vocab_items", sa.Column("promoted_by", sa.Text(), nullable=True))
    op.create_check_constraint(op.f("ck_work_vocab_items_status"), "work_vocab_items", "status IN ('active','candidate')")
    op.create_check_constraint(
        op.f("ck_work_vocab_items_candidate_scope"), "work_vocab_items",
        "(status = 'candidate') = (candidate_sku_id IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_work_vocab_items_candidate_source"), "work_vocab_items",
        "candidate_source IS NULL OR candidate_source IN ('ai','ai_inferred','rule','manual','import')",
    )
    # 同一 SKU、同一類、同名的候選只能有一筆（解析時重複出現的物件共用同一個候選）
    op.create_index(
        op.f("uq_work_vocab_items_candidate_name"), "work_vocab_items",
        ["candidate_sku_id", "kind", sa.text("lower(name_zh)")], unique=True,
        postgresql_where=sa.text("status = 'candidate' AND deleted_at IS NULL"),
    )
    op.add_column("wi_rows", sa.Column(
        "component_vocab_id", PG_UUID(as_uuid=True), sa.ForeignKey("work_vocab_items.id", ondelete="RESTRICT"),
        nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text("LOCK TABLE work_vocab_items, wi_rows IN SHARE ROW EXCLUSIVE MODE"))
    n = bind.execute(sa.text(SQL_COUNT_BLOCKERS)).scalar_one()
    if n:
        raise RuntimeError(
            f"v2_0057 downgrade refused: {n} candidate/promoted vocab item(s) or row(s) with a component exist. "
            "Downgrading would lose them; clear them first."
        )
    op.drop_column("wi_rows", "component_vocab_id")
    op.drop_index(op.f("uq_work_vocab_items_candidate_name"), table_name="work_vocab_items")
    op.drop_constraint(op.f("ck_work_vocab_items_candidate_source"), "work_vocab_items", type_="check")
    op.drop_constraint(op.f("ck_work_vocab_items_candidate_scope"), "work_vocab_items", type_="check")
    op.drop_constraint(op.f("ck_work_vocab_items_status"), "work_vocab_items", type_="check")
    for c in ("promoted_by", "promoted_at", "candidate_source", "candidate_sku_id", "status"):
        op.drop_column("work_vocab_items", c)
