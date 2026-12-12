"""v2_0058：每列的處理紀錄（ADR-041 §3）

- `row_stages`：每列每個處理階段的目前狀態（主鍵 row_id＋stage，會更新）。
- `row_events`：只追加的歷史（不改不刪；跟著工時表走）。

兩張表都**不對 `wi_rows`／`wi_draft_rows` 設 FK**：工時表存檔會整批刪掉再重寫 `wi_rows`，FK＋CASCADE 會把紀錄一起刪掉。
`row_id` 是列的終身 id（草稿 id＝寫入後的工時表列 id，ADR-041 §3.2 D1）。只對 `most_worksheets` 設 FK（CASCADE）。

`row_events` 只追加由 DB 強制（同 v2_0018 的稽核表）：UPDATE 一律拒絕；DELETE 只允許來自刪工時表的
CASCADE（FK 動作在系統觸發器內執行，pg_trigger_depth() > 1），直接 DELETE 拒絕。

downgrade：有任何紀錄時拒絕（會遺失處理紀錄）。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "v2_0058"
down_revision = "v2_0057"
branch_labels = None
depends_on = None

STAGES = ("input", "parse", "link", "compute", "human_edit", "confirm", "level", "approve")
EVENT_STAGES = (*STAGES, "delete")
OUTCOMES = ("done", "failed", "degraded", "skipped", "stale")
SQL_COUNT_BLOCKERS = "SELECT (SELECT count(*) FROM row_stages) + (SELECT count(*) FROM row_events)"


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN (" + ",".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.create_table(
        "row_stages",
        sa.Column("row_id", PG_UUID(as_uuid=True), nullable=False),
        sa.Column("worksheet_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("most_worksheets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.Column("ref_id", PG_UUID(as_uuid=True), nullable=True),
        sa.Column("detail", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("detail_version", sa.SmallInteger(), nullable=False, server_default=sa.text("1")),
        sa.PrimaryKeyConstraint("row_id", "stage", name=op.f("pk_row_stages")),
        sa.CheckConstraint(_in("stage", STAGES), name=op.f("ck_row_stages_stage")),
        sa.CheckConstraint(_in("outcome", OUTCOMES), name=op.f("ck_row_stages_outcome")),
        sa.CheckConstraint("octet_length(detail::text) <= 8192", name=op.f("ck_row_stages_detail_size")),
    )
    op.create_index(op.f("ix_row_stages_ws_stage_outcome"), "row_stages", ["worksheet_id", "stage", "outcome"])
    op.create_table(
        "row_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("row_id", PG_UUID(as_uuid=True), nullable=False),
        sa.Column("worksheet_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("most_worksheets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("changes", JSONB(), nullable=True),
        sa.Column("detail", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("detail_version", sa.SmallInteger(), nullable=False, server_default=sa.text("1")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_row_events")),
        sa.CheckConstraint(_in("stage", EVENT_STAGES), name=op.f("ck_row_events_stage")),
        sa.CheckConstraint(_in("outcome", OUTCOMES), name=op.f("ck_row_events_outcome")),
        sa.CheckConstraint(
            "octet_length(coalesce(changes::text, '')) + octet_length(detail::text) <= 16384",
            name=op.f("ck_row_events_size"),
        ),
    )
    op.create_index(op.f("ix_row_events_row"), "row_events", ["row_id", "occurred_at"])
    op.create_index(op.f("ix_row_events_ws"), "row_events", ["worksheet_id", "occurred_at"])
    op.execute(sa.text("""
        CREATE OR REPLACE FUNCTION row_events_append_only() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
                RETURN OLD;  -- 刪工時表的 CASCADE
            END IF;
            RAISE EXCEPTION 'row_events is append-only: % is forbidden', TG_OP;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text(
        "CREATE TRIGGER trg_row_events_no_update BEFORE UPDATE ON row_events "
        "FOR EACH ROW EXECUTE FUNCTION row_events_append_only()"))
    op.execute(sa.text(
        "CREATE TRIGGER trg_row_events_no_delete BEFORE DELETE ON row_events "
        "FOR EACH ROW EXECUTE FUNCTION row_events_append_only()"))


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text("LOCK TABLE row_stages, row_events IN SHARE ROW EXCLUSIVE MODE"))
    n = bind.execute(sa.text(SQL_COUNT_BLOCKERS)).scalar_one()
    if n:
        raise RuntimeError(f"v2_0058 downgrade refused: {n} row record(s) exist; downgrading would lose them.")
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_row_events_no_delete ON row_events"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_row_events_no_update ON row_events"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS row_events_append_only()"))
    op.drop_index(op.f("ix_row_events_ws"), table_name="row_events")
    op.drop_index(op.f("ix_row_events_row"), table_name="row_events")
    op.drop_table("row_events")
    op.drop_index(op.f("ix_row_stages_ws_stage_outcome"), table_name="row_stages")
    op.drop_table("row_stages")
