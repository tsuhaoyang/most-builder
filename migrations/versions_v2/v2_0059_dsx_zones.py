"""v2_0059：區域改由 DSX 同步（ADR-041 §3.5）

- `zone_categories`：固定五種（pick 拿料區、assembly 組裝區、tool 工具區、trash 垃圾桶、fixture 治具區），內建、不可自訂。
- `sku_zones`：同步時由 DSX 建立／更新。拿掉 `dsx_object_id`（使用者綁物件）；加 `dsx_zone_code`（DSX 編號，必填，
  同 SKU 唯一）、`dsx_missing_at`（最近一次同步 DSX 已無這個區域；仍有物件歸在它底下所以留著）。名稱取 DSX 顯示名稱，
  不再要求同 SKU 唯一（以 DSX 編號為準）。
- `sku_placement_snapshots`：加 `zones`（DSX 回的區域原樣）與 `operator`（作業員 DSX 編號與身體中心座標）。

開發階段資料可移除（ADR-041 §3.2 D6）：區域、歸區、座標快照、距離建議全部清掉，不轉換舊資料（舊區域沒有 DSX 編號）。

downgrade：有任何區域、快照或歸區時拒絕（新資料沒有 `dsx_object_id` 可還原）。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "v2_0059"
down_revision = "v2_0058"
branch_labels = None
depends_on = None

CATEGORIES = (
    ("pick", "拿料區", "Pick", 10),
    ("assembly", "組裝區", "Assembly", 20),
    ("tool", "工具區", "Tools", 30),
    ("trash", "垃圾桶", "Trash", 40),
    ("fixture", "治具區", "Fixtures", 50),
)
# v2_0054 的內建類別（downgrade 還原用）
OLD_CATEGORIES = (
    ("work_surface", "作業區", "Work surface", 10),
    ("incoming", "來料區", "Incoming material", 20),
    ("outgoing", "放料區", "Finished parts", 30),
    ("tool", "工具區", "Tools", 40),
    ("fixture", "治具區", "Fixtures", 50),
    ("other", "其他", "Other", 90),
)
SQL_COUNT_BLOCKERS = (
    "SELECT (SELECT count(*) FROM sku_zones) + (SELECT count(*) FROM sku_placement_snapshots) "
    "+ (SELECT count(*) FROM sku_object_zones)"
)
_LOCK = ("LOCK TABLE zone_categories, sku_zones, sku_placement_snapshots, sku_object_zones, "
         "wi_row_distance_suggestions IN SHARE ROW EXCLUSIVE MODE")


def _categories(rows: tuple[tuple[str, str, str, int], ...]) -> None:
    cats = sa.table(
        "zone_categories",
        sa.column("code", sa.Text), sa.column("name_zh", sa.Text), sa.column("name_en", sa.Text),
        sa.column("sort_order", sa.Integer), sa.column("builtin", sa.Boolean), sa.column("created_by", sa.Text),
    )
    op.bulk_insert(cats, [
        {"code": c, "name_zh": zh, "name_en": en, "sort_order": o, "builtin": True, "created_by": "system"}
        for c, zh, en, o in rows
    ])


def _clear() -> None:
    for t in ("wi_row_distance_suggestions", "sku_object_zones", "sku_zones", "sku_placement_snapshots",
              "zone_categories"):
        op.execute(sa.text(f"DELETE FROM {t}"))


def upgrade() -> None:
    op.execute(sa.text(_LOCK))
    _clear()
    codes = ",".join(f"'{c}'" for c, *_ in CATEGORIES)
    op.create_check_constraint("fixed_codes", "zone_categories", f"code IN ({codes})")
    _categories(CATEGORIES)

    op.drop_constraint("uq_sku_zones_sku_name", "sku_zones", type_="unique")
    op.drop_column("sku_zones", "dsx_object_id")
    op.add_column("sku_zones", sa.Column("dsx_zone_code", sa.Text, nullable=False))
    op.add_column("sku_zones", sa.Column("dsx_missing_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_sku_zones_sku_code", "sku_zones", ["sku_id", "dsx_zone_code"])

    op.add_column("sku_placement_snapshots",
                  sa.Column("zones", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.add_column("sku_placement_snapshots", sa.Column("operator", JSONB))


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text(_LOCK))
    n = bind.execute(sa.text(SQL_COUNT_BLOCKERS)).scalar_one()
    if n:
        raise RuntimeError(
            f"v2_0059 downgrade refused: {n} zone / snapshot / assignment row(s) exist. "
            "Zones synced from DSX have no dsx_object_id to restore. Delete them first."
        )
    op.drop_column("sku_placement_snapshots", "operator")
    op.drop_column("sku_placement_snapshots", "zones")
    op.drop_constraint("uq_sku_zones_sku_code", "sku_zones", type_="unique")
    op.drop_column("sku_zones", "dsx_missing_at")
    op.drop_column("sku_zones", "dsx_zone_code")
    op.add_column("sku_zones", sa.Column("dsx_object_id", sa.Text))
    op.create_unique_constraint("uq_sku_zones_sku_name", "sku_zones", ["sku_id", "name"])
    op.execute(sa.text("DELETE FROM wi_row_distance_suggestions"))
    op.execute(sa.text("DELETE FROM zone_categories"))
    op.drop_constraint("fixed_codes", "zone_categories", type_="check")
    _categories(OLD_CATEGORIES)
