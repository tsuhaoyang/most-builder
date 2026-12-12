"""v2_0060：SKU 工作站設置改成版本制（ADR-041 §3.5 修訂）

- 新表 `sku_layout_versions`：一個版本＝某時間點 DSX 回報的整份設置（作業員身體中心、DSX 完整場景 `scene`）。
  **不可變**：trigger 擋 UPDATE；DELETE 只放行 SKU 刪除的 CASCADE（pg_trigger_depth() > 1，同 v2_0058 的 row_events）。
- `sku_zones` 改為屬於版本（`layout_version_id`），座標必填，也不可變。拿掉 `sku_id`、`dsx_missing_at`、`center_snapshot_id`。
- `sku_object_zones` 改為屬於版本：主鍵 (layout_version_id, vocab_item_id)，區域必須是同一版本的（複合 FK）。可編輯。
- 拿掉 `sku_placement_snapshots`；`wi_row_distance_suggestions.snapshot_id` 改名 `layout_version_id`。
- `most_worksheets.layout_version_id`：釘住的版本（可為 NULL）。
- `layout_sessions`：MOST 開過的 DSX session（session_id、SKU、模式、以哪一版為底、誰開的）。擷取與關閉都要對得上
  這張表（session 屬於哪個 SKU 由 MOST 記，DSX 的回應不帶 SKU），也用來限制每人同時開的 session 數。
- `sku_zones` 只能在建立版本的同一個交易裡新增（trigger 比對版本的 created_at 與交易時間），之後不能再塞新區域。

開發階段資料可移除（ADR-041 §3.2 D6）：區域、歸區、座標快照、距離建議全部清掉，不轉換舊資料。
downgrade：有任何版本、區域或歸區時拒絕（版本制的資料沒有舊表可還原）。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "v2_0060"
down_revision = "v2_0059"
branch_labels = None
depends_on = None

MAX_SCENE_BYTES = 1024 * 1024
SQL_COUNT_BLOCKERS = (
    "SELECT (SELECT count(*) FROM sku_layout_versions) + (SELECT count(*) FROM sku_zones) "
    "+ (SELECT count(*) FROM sku_object_zones)"
)
_LOCK_UP = ("LOCK TABLE sku_zones, sku_object_zones, sku_placement_snapshots, wi_row_distance_suggestions, "
            "most_worksheets IN SHARE ROW EXCLUSIVE MODE")
_LOCK_DOWN = ("LOCK TABLE sku_layout_versions, sku_zones, sku_object_zones, wi_row_distance_suggestions, "
              "most_worksheets IN SHARE ROW EXCLUSIVE MODE")
_TRIGGER_FN = "layout_rows_immutable"
_INSERT_FN = "sku_zones_insert_with_version"


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()"))


def _coord(prefix: str, nullable: bool) -> list[sa.Column]:
    return [sa.Column(f"{prefix}_{a}", sa.Numeric(10, 2), nullable=nullable) for a in ("x", "y", "z")]


def _immutable(table: str) -> None:
    op.execute(sa.text(f"CREATE TRIGGER trg_{table}_no_update BEFORE UPDATE ON {table} "
                       f"FOR EACH ROW EXECUTE FUNCTION {_TRIGGER_FN}()"))
    op.execute(sa.text(f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} "
                       f"FOR EACH ROW EXECUTE FUNCTION {_TRIGGER_FN}()"))
    op.execute(sa.text(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
                       f"FOR EACH STATEMENT EXECUTE FUNCTION {_TRIGGER_FN}()"))


def upgrade() -> None:
    op.execute(sa.text(_LOCK_UP))
    for t in ("wi_row_distance_suggestions", "sku_object_zones", "sku_zones", "sku_placement_snapshots"):
        op.execute(sa.text(f"DELETE FROM {t}"))
    # 舊結構：先拿掉對快照與區域的參照，再拆表
    op.drop_column("wi_row_distance_suggestions", "snapshot_id")  # 連同它的 FK
    op.drop_table("sku_object_zones")
    op.drop_table("sku_zones")
    op.drop_table("sku_placement_snapshots")

    op.execute(sa.text(f"""
        CREATE OR REPLACE FUNCTION {_TRIGGER_FN}() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
                RETURN OLD;  -- SKU（或版本）刪除的 CASCADE（假設沒有別的 trigger 在內部刪這兩張表）
            END IF;
            RAISE EXCEPTION '% is immutable: % is forbidden', TG_TABLE_NAME, TG_OP;
        END;
        $$ LANGUAGE plpgsql
    """))

    op.create_table(
        "sku_layout_versions",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("sku_id", PG_UUID(as_uuid=True), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("base_version_id", PG_UUID(as_uuid=True), nullable=True),
        sa.Column("operator", JSONB(), nullable=True),
        sa.Column("scene", JSONB(), nullable=False),
        sa.Column("scene_hash", sa.Text(), nullable=False),
        sa.Column("scene_bytes", sa.Integer(), nullable=False),
        sa.Column("zone_count", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("sku_id", "version_no", name="uq_sku_layout_versions_sku_version"),
        sa.UniqueConstraint("id", "sku_id", name="uq_sku_layout_versions_id_sku"),
        sa.CheckConstraint("version_no >= 1", name="version_positive"),
        sa.CheckConstraint(f"scene_bytes BETWEEN 0 AND {MAX_SCENE_BYTES}", name="scene_size"),
    )
    _immutable("sku_layout_versions")

    op.create_table(
        "sku_zones",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("layout_version_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("sku_layout_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("zone_categories.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("dsx_zone_code", sa.Text(), nullable=False),
        *_coord("center", nullable=False),
        sa.Column("dsx_objects", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.UniqueConstraint("layout_version_id", "dsx_zone_code", name="uq_sku_zones_version_code"),
        sa.UniqueConstraint("id", "layout_version_id", name="uq_sku_zones_id_version"),
    )
    _immutable("sku_zones")
    # 區域只能在建立版本的同一個交易裡新增（版本的 created_at＝交易開始時間）；之後不能再對既有版本塞新區域
    op.execute(sa.text(f"""
        CREATE OR REPLACE FUNCTION {_INSERT_FN}() RETURNS trigger AS $$
        BEGIN
            IF (SELECT created_at FROM sku_layout_versions WHERE id = NEW.layout_version_id) IS DISTINCT FROM now() THEN
                RAISE EXCEPTION 'sku_zones is immutable: zones can only be added in the transaction that creates the version';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text(f"CREATE TRIGGER trg_sku_zones_insert_with_version BEFORE INSERT ON sku_zones "
                       f"FOR EACH ROW EXECUTE FUNCTION {_INSERT_FN}()"))

    op.create_table(
        "sku_object_zones",
        sa.Column("layout_version_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("sku_layout_versions.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("vocab_item_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("work_vocab_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("zone_id", PG_UUID(as_uuid=True), nullable=False),
        *_coord("object", nullable=True),
        sa.Column("assigned_by", sa.Text(), nullable=False),
        _ts("assigned_at"),
        sa.ForeignKeyConstraint(
            ["zone_id", "layout_version_id"], ["sku_zones.id", "sku_zones.layout_version_id"],
            name="fk_sku_object_zones_zone_same_version",
        ),
        sa.CheckConstraint(
            "(object_x IS NULL) = (object_y IS NULL) AND (object_y IS NULL) = (object_z IS NULL)",
            name="object_complete",
        ),
    )
    op.create_index("ix_sku_object_zones_zone", "sku_object_zones", ["zone_id"])

    op.create_table(
        "layout_sessions",
        sa.Column("session_id", sa.Text(), primary_key=True),
        sa.Column("sku_id", PG_UUID(as_uuid=True), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("base_version_id", PG_UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        _ts("created_at"),
        sa.CheckConstraint("mode IN ('edit','view')", name="mode"),
    )
    op.create_index("ix_layout_sessions_user_created", "layout_sessions", ["created_by", "created_at"])

    op.add_column("wi_row_distance_suggestions", sa.Column(
        "layout_version_id", PG_UUID(as_uuid=True),
        sa.ForeignKey("sku_layout_versions.id", ondelete="SET NULL", name="fk_wi_row_dist_sugg_layout_version"),
        nullable=True))
    op.add_column("most_worksheets", sa.Column(
        "layout_version_id", PG_UUID(as_uuid=True),
        sa.ForeignKey("sku_layout_versions.id", ondelete="SET NULL"), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text(_LOCK_DOWN))
    n = bind.execute(sa.text(SQL_COUNT_BLOCKERS)).scalar_one()
    if n:
        raise RuntimeError(
            f"v2_0060 downgrade refused: {n} layout version / zone / assignment row(s) exist. "
            "Layout versions are immutable history with no old table to restore into. Delete them first."
        )
    op.drop_table("layout_sessions")
    op.drop_column("most_worksheets", "layout_version_id")
    op.drop_column("wi_row_distance_suggestions", "layout_version_id")
    op.drop_index("ix_sku_object_zones_zone", table_name="sku_object_zones")
    op.drop_table("sku_object_zones")
    op.drop_table("sku_zones")
    op.drop_table("sku_layout_versions")
    op.execute(sa.text(f"DROP FUNCTION IF EXISTS {_INSERT_FN}()"))
    op.execute(sa.text(f"DROP FUNCTION IF EXISTS {_TRIGGER_FN}()"))

    # v2_0059 的結構（同步覆寫制）
    op.create_table(
        "sku_placement_snapshots",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("sku_id", PG_UUID(as_uuid=True), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("dsx_station_id", sa.Text(), nullable=False),
        sa.Column("placement_revision", sa.Integer(), nullable=False),
        sa.Column("placements", JSONB(), nullable=False),
        sa.Column("zones", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("operator", JSONB(), nullable=True),
        sa.Column("placement_count", sa.Integer(), nullable=False),
        sa.Column("synced_by", sa.Text(), nullable=False),
        _ts("synced_at"),
    )
    op.create_index("ix_sku_placement_snapshots_sku_synced", "sku_placement_snapshots", ["sku_id", "synced_at"])
    op.create_table(
        "sku_zones",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("sku_id", PG_UUID(as_uuid=True), sa.ForeignKey("skus.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("zone_categories.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("dsx_zone_code", sa.Text(), nullable=False),
        sa.Column("dsx_missing_at", sa.DateTime(timezone=True), nullable=True),
        *_coord("center", nullable=True),
        sa.Column("center_snapshot_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("sku_placement_snapshots.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        _ts("created_at"),
        sa.Column("updated_by", sa.Text(), nullable=True),
        _ts("updated_at"),
        sa.UniqueConstraint("sku_id", "dsx_zone_code", name="uq_sku_zones_sku_code"),
        sa.UniqueConstraint("id", "sku_id", name="uq_sku_zones_id_sku"),
        sa.CheckConstraint(
            "(center_x IS NULL) = (center_y IS NULL) AND (center_y IS NULL) = (center_z IS NULL)",
            name="center_complete",
        ),
    )
    op.create_table(
        "sku_object_zones",
        sa.Column("sku_id", PG_UUID(as_uuid=True), sa.ForeignKey("skus.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("vocab_item_id", PG_UUID(as_uuid=True),
                  sa.ForeignKey("work_vocab_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("zone_id", PG_UUID(as_uuid=True), nullable=False),
        *_coord("object", nullable=True),
        sa.Column("assigned_by", sa.Text(), nullable=False),
        _ts("assigned_at"),
        sa.ForeignKeyConstraint(["zone_id", "sku_id"], ["sku_zones.id", "sku_zones.sku_id"],
                                name="fk_sku_object_zones_zone_same_sku", ondelete="RESTRICT"),
        sa.CheckConstraint(
            "(object_x IS NULL) = (object_y IS NULL) AND (object_y IS NULL) = (object_z IS NULL)",
            name="object_complete",
        ),
    )
    op.create_index("ix_sku_object_zones_zone", "sku_object_zones", ["zone_id"])
    op.add_column("wi_row_distance_suggestions", sa.Column(
        "snapshot_id", PG_UUID(as_uuid=True),
        sa.ForeignKey("sku_placement_snapshots.id", ondelete="SET NULL", name="fk_wi_row_dist_sugg_snapshot"),
        nullable=True))
