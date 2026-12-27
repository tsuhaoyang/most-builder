"""v2_0066：工作站設置掛在工時表版本（ADR-047 D1、D7，實作計畫步驟 2）

純加法（ADR-011），本步驟程式仍以 sku_id 找設置，不改找法：

1. `process_versions`：加 `owner_employee_no`（nullable，由 `created_by` 回填；NULL 維持 NULL）、
   UNIQUE(`id`,`sku_id`)（給複合 FK 用）。
2. `sku_layout_versions`：加 `process_version_id`（nullable；複合 FK (`process_version_id`,`sku_id`) →
   `process_versions`(`id`,`sku_id`) ON DELETE CASCADE）。UNIQUE(`sku_id`,`version_no`) 換成兩條 partial unique：
   有 `process_version_id` 者 (`process_version_id`,`version_no`)，NULL 者維持 (`sku_id`,`version_no`)
   （沿用原名 `uq_sku_layout_versions_sku_version`，違反時的錯誤訊息不變）。
3. `layout_sessions`：加 `process_version_id`（nullable，同樣的複合 FK）。
4. 不可變 trigger：`sku_layout_versions` 的 UPDATE 改走新函式，只放行 `process_version_id` 由 NULL 設為值
   （其餘欄位須相同）；其他表、DELETE、TRUNCATE 仍用 `layout_rows_immutable`。
5. 回填（D7）：每個設置版本 L 找釘住它的工時表（`most_worksheets.layout_version_id = L`）。
   取得 L 的是「最早釘住者」：凍結狀態（approved／retired）的工時表優先，其次 `created_at`，再次工時表 id
   （已核准版本的釘版 id 與距離建議 FK 因此不變）。`process_version_id` 設為它，L 的 id 不變。
   其餘每份各複製一份 L：新 id、`base_version_id`＝L、**`version_no` 沿用來源（與 ADR-047 D7 同號）**，
   `created_at`＝NOW()（與版本同交易，才過得了 sku_zones 的 INSERT trigger）。區域、歸區複製
   （`sku_zones` 有 UNIQUE(`layout_version_id`,`dsx_zone_code`)＝`uq_sku_zones_version_code`，歸區靠區域編號對到複本區域）。
   `most_worksheets.default_fixture_zone_id`（只對來源版本的區域）與 `wi_row_distance_suggestions.layout_version_id`
   改指複本，建議的 `endpoints` JSON 內的 `zone_id`、`layout_version_id` 也改寫成複本的。
   複本的 `created_by` 保留原作者。
   沒有任何工時表釘住的版本（孤兒）與未釘版的工時表不動（`process_version_id` 維持 NULL）。
6. 同號版本的「最新版」：複本與原版同 `version_no` 時，程式以
   `ORDER BY version_no DESC, created_at ASC, id ASC` 找最新版，較早建立的原版勝出，所以遷移前後
   `latest_version(sku)` 的 id 不變。NULL 的 `process_version_id` 仍受舊 partial unique（`sku_id`,`version_no`）管，
   複本都有 `process_version_id`，不與它衝突。
7. 擁有者回填：`NULLIF(btrim(created_by), '')`，空字串與 NULL 都維持 NULL。

已知影響（要在遷移前告知）：複本工時表的 pending 草稿，計算輸入指紋含釘住的設置版本 id 與區域 id，
這些改變後會判 `compute_stale`。這是自動項目，確認草稿時系統自動重算，不會擋下。
預計變 stale 的數量由 `scripts/adr047_layout_migration_report.py` 列出。

downgrade：**回填後不可降級，請用備份還原。** 只有完全沒有 `process_version_id` 資料
（沒有任何歸屬或複本）時才能降級。

Revision ID: v2_0066
Revises: v2_0065
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any, NamedTuple

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

logger = logging.getLogger("alembic.runtime.migration")

revision = "v2_0066"
down_revision = "v2_0065"
branch_labels = None
depends_on = None

_UPDATE_FN = "sku_layout_versions_guard_update"
_TRIGGER_FN = "layout_rows_immutable"
_LOCK = ("LOCK TABLE process_versions, sku_layout_versions, sku_zones, sku_object_zones, layout_sessions, "
         "wi_row_distance_suggestions, most_worksheets IN SHARE ROW EXCLUSIVE MODE")


# ── 回填的分組邏輯（純函式，無 DB；unit 測試直接載入本檔） ───────────────────────────

class VersionRow(NamedTuple):
    id: uuid.UUID
    sku_id: uuid.UUID
    version_no: int


class PinRow(NamedTuple):
    """一份釘了設置版本的工時表。"""

    worksheet_id: uuid.UUID
    process_version_id: uuid.UUID
    sku_id: uuid.UUID
    layout_version_id: uuid.UUID
    created_at: datetime
    status: str = "draft"  # process_versions.status；approved／retired 為凍結


FROZEN_STATUSES = ("approved", "retired")


class CopyPlan(NamedTuple):
    source_version_id: uuid.UUID
    worksheet_id: uuid.UUID
    process_version_id: uuid.UUID
    sku_id: uuid.UUID
    new_version_no: int
    new_version_id: uuid.UUID


class BackfillPlan(NamedTuple):
    # 版本 id → 取得它的 process_version_id（最早釘住的工時表）
    owners: dict[uuid.UUID, uuid.UUID]
    copies: list[CopyPlan]


def plan_backfill(versions: list[VersionRow], pins: list[PinRow]) -> BackfillPlan:
    """最早釘住某版的工時表拿原版本，其餘各複製一份；沒人釘的版本不動。

    最早＝(非凍結, created_at, worksheet_id) 最小，凍結（approved／retired）者優先。複本沿用來源的
    version_no（ADR-047 D7）；複本依 (來源 version_no, 工時表 created_at, worksheet_id) 排序，
    結果與輸入順序無關。
    """
    by_id = {v.id: v for v in versions}
    pins_by_version: dict[uuid.UUID, list[PinRow]] = {}
    for p in pins:
        v = by_id.get(p.layout_version_id)
        if v is None:
            raise ValueError(f"worksheet {p.worksheet_id} pins unknown layout version {p.layout_version_id}")
        if v.sku_id != p.sku_id:
            raise ValueError(
                f"worksheet {p.worksheet_id} (sku {p.sku_id}) pins layout version {v.id} of another sku {v.sku_id}")
        pins_by_version.setdefault(v.id, []).append(p)

    owners: dict[uuid.UUID, uuid.UUID] = {}
    pending: list[tuple[VersionRow, PinRow]] = []
    for vid, ps in pins_by_version.items():
        ordered = sorted(ps, key=lambda p: (p.status not in FROZEN_STATUSES, p.created_at, str(p.worksheet_id)))
        owners[vid] = ordered[0].process_version_id
        pending.extend((by_id[vid], p) for p in ordered[1:])

    copies: list[CopyPlan] = []
    for v, p in sorted(pending, key=lambda t: (str(t[0].sku_id), t[0].version_no, t[1].created_at,
                                               str(t[1].worksheet_id))):
        copies.append(CopyPlan(source_version_id=v.id, worksheet_id=p.worksheet_id,
                               process_version_id=p.process_version_id, sku_id=v.sku_id,
                               new_version_no=v.version_no, new_version_id=uuid.uuid4()))
    return BackfillPlan(owners=owners, copies=copies)


def rewrite_endpoints(endpoints: dict[str, Any], zone_map: dict[str, str], src: uuid.UUID, new: uuid.UUID) -> dict[str, Any]:
    """距離建議的 endpoints（{"from": {...}, "to": {...}}）：zone_id 依舊→新區域對照、layout_version_id 改成複本。"""
    out = dict(endpoints)
    for side in ("from", "to"):
        e = out.get(side)
        if not isinstance(e, dict):
            continue
        e = dict(e)
        if e.get("zone_id") in zone_map:
            e["zone_id"] = zone_map[e["zone_id"]]
        if e.get("layout_version_id") == str(src):
            e["layout_version_id"] = str(new)
        out[side] = e
    return out


# ── 回填的 SQL ────────────────────────────────────────────────────────────────

def _apply_plan(bind: sa.Connection, plan: BackfillPlan) -> None:
    for vid, pvid in plan.owners.items():
        bind.execute(sa.text("UPDATE sku_layout_versions SET process_version_id = :pv WHERE id = :v"),
                     {"pv": pvid, "v": vid})
    for c in plan.copies:
        p = {"new": c.new_version_id, "src": c.source_version_id, "no": c.new_version_no,
             "pv": c.process_version_id, "ws": c.worksheet_id}
        # created_at 必須是 NOW()（交易開始時間），sku_zones 的 INSERT trigger 靠它判斷「同一個交易」
        bind.execute(sa.text(
            "INSERT INTO sku_layout_versions (id, sku_id, process_version_id, version_no, base_version_id, operator, "
            "scene, scene_hash, scene_bytes, zone_count, created_by, created_at) "
            "SELECT :new, sku_id, :pv, :no, id, operator, scene, scene_hash, scene_bytes, zone_count, created_by, NOW() "
            "FROM sku_layout_versions WHERE id = :src"), p)
        bind.execute(sa.text(
            "INSERT INTO sku_zones (id, layout_version_id, category_id, name, dsx_zone_code, center_x, center_y, "
            "center_z, dsx_objects) "
            "SELECT gen_random_uuid(), :new, category_id, name, dsx_zone_code, center_x, center_y, center_z, "
            "dsx_objects FROM sku_zones WHERE layout_version_id = :src"), p)
        bind.execute(sa.text(
            "INSERT INTO sku_object_zones (layout_version_id, vocab_item_id, zone_id, object_x, object_y, object_z, "
            "assigned_by, assigned_at) "
            "SELECT :new, oz.vocab_item_id, nz.id, oz.object_x, oz.object_y, oz.object_z, oz.assigned_by, "
            "oz.assigned_at FROM sku_object_zones oz "
            "JOIN sku_zones sz ON sz.id = oz.zone_id "
            "JOIN sku_zones nz ON nz.layout_version_id = :new AND nz.dsx_zone_code = sz.dsx_zone_code "
            "WHERE oz.layout_version_id = :src"), p)
        had_fixture = bind.execute(sa.text(
            "SELECT default_fixture_zone_id IS NOT NULL FROM most_worksheets WHERE id = :ws"), p).scalar_one()
        hit = bind.execute(sa.text(
            "UPDATE most_worksheets m SET default_fixture_zone_id = nz.id "
            "FROM sku_zones sz JOIN sku_zones nz ON nz.layout_version_id = :new AND nz.dsx_zone_code = sz.dsx_zone_code "
            "WHERE m.id = :ws AND sz.id = m.default_fixture_zone_id AND sz.layout_version_id = :src"), p).rowcount
        if had_fixture and not hit:
            logger.warning("v2_0066: worksheet %s default_fixture_zone_id is not a zone of source layout version %s; "
                           "left unchanged", c.worksheet_id, c.source_version_id)
        bind.execute(sa.text(
            "UPDATE most_worksheets SET layout_version_id = :new WHERE id = :ws"), p)
        zone_map = {str(r[0]): str(r[1]) for r in bind.execute(sa.text(
            "SELECT sz.id, nz.id FROM sku_zones sz JOIN sku_zones nz ON nz.layout_version_id = :new "
            "AND nz.dsx_zone_code = sz.dsx_zone_code WHERE sz.layout_version_id = :src"), p)}
        for sid, ep in bind.execute(sa.text(
                "SELECT id, endpoints FROM wi_row_distance_suggestions WHERE worksheet_id = :ws "
                "AND layout_version_id = :src"), p).all():
            bind.execute(sa.text("UPDATE wi_row_distance_suggestions SET endpoints = CAST(:e AS jsonb), "
                                 "layout_version_id = :new WHERE id = :sid"),
                         {**p, "sid": sid, "e": json.dumps(rewrite_endpoints(ep, zone_map, c.source_version_id,
                                                                            c.new_version_id))})


def _backfill(bind: sa.Connection) -> BackfillPlan:
    versions = [VersionRow(r.id, r.sku_id, r.version_no) for r in bind.execute(sa.text(
        "SELECT id, sku_id, version_no FROM sku_layout_versions"))]
    pins = [PinRow(r.id, r.process_version_id, r.sku_id, r.layout_version_id, r.created_at, r.status) for r in bind.execute(sa.text(
        "SELECT m.id, m.process_version_id, pv.sku_id, m.layout_version_id, m.created_at, pv.status FROM most_worksheets m "
        "JOIN process_versions pv ON pv.id = m.process_version_id WHERE m.layout_version_id IS NOT NULL"))]
    plan = plan_backfill(versions, pins)
    _apply_plan(bind, plan)
    return plan


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text(_LOCK))

    op.add_column("process_versions", sa.Column("owner_employee_no", sa.Text(), nullable=True))
    op.execute(sa.text("UPDATE process_versions SET owner_employee_no = NULLIF(btrim(created_by), '') WHERE created_by IS NOT NULL"))
    op.create_unique_constraint("uq_process_versions_id_sku", "process_versions", ["id", "sku_id"])

    op.add_column("sku_layout_versions", sa.Column("process_version_id", PG_UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_sku_layout_versions_process_version_same_sku", "sku_layout_versions", "process_versions",
        ["process_version_id", "sku_id"], ["id", "sku_id"], ondelete="CASCADE")
    op.drop_constraint("uq_sku_layout_versions_sku_version", "sku_layout_versions", type_="unique")
    op.create_index("uq_sku_layout_versions_sku_version", "sku_layout_versions", ["sku_id", "version_no"],
                    unique=True, postgresql_where=sa.text("process_version_id IS NULL"))
    op.create_index("uq_sku_layout_versions_pv_version", "sku_layout_versions", ["process_version_id", "version_no"],
                    unique=True, postgresql_where=sa.text("process_version_id IS NOT NULL"))

    op.add_column("layout_sessions", sa.Column("process_version_id", PG_UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_layout_sessions_process_version_same_sku", "layout_sessions", "process_versions",
        ["process_version_id", "sku_id"], ["id", "sku_id"], ondelete="CASCADE")

    op.execute(sa.text(f"""
        CREATE OR REPLACE FUNCTION {_UPDATE_FN}() RETURNS trigger AS $$
        BEGIN
            -- 唯一放行的 UPDATE：process_version_id 由 NULL 設為值，其餘欄位完全相同
            IF OLD.process_version_id IS NULL AND NEW.process_version_id IS NOT NULL
               AND (to_jsonb(NEW) - 'process_version_id') = (to_jsonb(OLD) - 'process_version_id') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '% is immutable: % is forbidden', TG_TABLE_NAME, TG_OP;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("DROP TRIGGER trg_sku_layout_versions_no_update ON sku_layout_versions"))
    op.execute(sa.text(f"CREATE TRIGGER trg_sku_layout_versions_no_update BEFORE UPDATE ON sku_layout_versions "
                       f"FOR EACH ROW EXECUTE FUNCTION {_UPDATE_FN}()"))

    _backfill(bind)


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text(_LOCK))
    n = bind.execute(sa.text("SELECT (SELECT count(*) FROM sku_layout_versions WHERE process_version_id IS NOT NULL) "
                             "+ (SELECT count(*) FROM layout_sessions WHERE process_version_id IS NOT NULL)")).scalar_one()
    if n:
        raise RuntimeError(
            f"v2_0066 downgrade refused: {n} row(s) carry process_version_id (layout versions, including per-worksheet "
            "copies, or sessions). Downgrade is not possible after backfill: copies cannot be merged back without "
            "losing per-worksheet assignments. Restore from backup instead.")
    op.execute(sa.text("DROP TRIGGER trg_sku_layout_versions_no_update ON sku_layout_versions"))
    op.execute(sa.text(f"CREATE TRIGGER trg_sku_layout_versions_no_update BEFORE UPDATE ON sku_layout_versions "
                       f"FOR EACH ROW EXECUTE FUNCTION {_TRIGGER_FN}()"))
    op.execute(sa.text(f"DROP FUNCTION {_UPDATE_FN}()"))
    op.drop_constraint("fk_layout_sessions_process_version_same_sku", "layout_sessions", type_="foreignkey")
    op.drop_column("layout_sessions", "process_version_id")
    op.drop_index("uq_sku_layout_versions_pv_version", table_name="sku_layout_versions")
    op.drop_index("uq_sku_layout_versions_sku_version", table_name="sku_layout_versions")
    op.create_unique_constraint("uq_sku_layout_versions_sku_version", "sku_layout_versions", ["sku_id", "version_no"])
    op.drop_constraint("fk_sku_layout_versions_process_version_same_sku", "sku_layout_versions", type_="foreignkey")
    op.drop_column("sku_layout_versions", "process_version_id")
    op.drop_constraint("uq_process_versions_id_sku", "process_versions", type_="unique")
    op.drop_column("process_versions", "owner_employee_no")
