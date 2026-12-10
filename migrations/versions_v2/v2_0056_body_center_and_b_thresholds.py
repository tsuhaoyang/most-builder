"""v2_0056：建模政策新版本——人端量測高度改身體中心、加 B 的高度門檻（ADR-040 D3，V1）

以目前的預設建模政策為底，發布 MODELING_FACTORY 的下一版，`distance` 段為：

- `reach_foot_threshold_cm`：沿用底版（沒有就 70）
- `person_offset_cm`：[0, 0, 95]（身體中心，取代肩高 140）。底版若是 admin 自訂過的偏移（不是 [0,0,140]）就保留，
  不悄悄蓋掉人的設定
- `body_height_cm` 170、`bend_below_cm` 50、`overhead_above_cm` 150（B 的建議門檻）

並把預設指到新版本。**既有工時表記住自己的版本，不受影響**；之後新建的工時表才用新版本
（同 `policy_service.publish_distance_settings` 的語意）。

downgrade：新版本已被任何工時表或距離建議引用時拒絕（那些工時表會失去自己的政策）；
否則刪掉新版本，預設改回其餘已發布版本中版本號最大者（發布流程一律把預設指向最新版）。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "v2_0056"
down_revision = "v2_0055"
branch_labels = None
depends_on = None

MODELING_FACTORY_CODE = "MODELING_FACTORY"
MODELING_FACTORY_V1_ID = "a1000000-0000-4000-8000-000000000001"
# 本 migration 建的版本以 created_by 標記（downgrade 用；不往 policy_json 塞非政策欄位）
MARKER = "migration:v2_0056"


def _canonical(obj) -> str:
    # 與 policy_service.canonical_json 相同（content_hash 要對得上）
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('modeling_policy_defaults'))"))
    base = bind.execute(sa.text(
        "SELECT v.id, v.site_id, v.process_type, v.schema_version, v.compiler_contract_version, v.policy_json "
        "FROM modeling_policy_versions v "
        "WHERE v.id = COALESCE((SELECT version_id FROM modeling_policy_defaults WHERE code = :code), CAST(:v1 AS uuid))"
    ), {"code": MODELING_FACTORY_CODE, "v1": MODELING_FACTORY_V1_ID}).mappings().first()
    if base is None:
        return  # 沒有任何建模政策（不該發生；v2_0030 會種 V1）：不發布，解析時照舊 fail closed
    policy_json = dict(base["policy_json"] or {})
    old = dict(policy_json.get("distance") or {})
    policy_json["distance"] = {
        "reach_foot_threshold_cm": float(old.get("reach_foot_threshold_cm", 70.0)),
        "person_offset_cm": (
            [0.0, 0.0, 95.0] if [float(v) for v in old.get("person_offset_cm", [0, 0, 140])] == [0.0, 0.0, 140.0]
            else [float(v) for v in old["person_offset_cm"]]
        ),
        "body_height_cm": 170.0,
        "bend_below_cm": 50.0,
        "overhead_above_cm": 150.0,
    }
    next_no = bind.execute(sa.text(
        "SELECT COALESCE(MAX(version_no), 0) + 1 FROM modeling_policy_versions WHERE code = :code"
    ), {"code": MODELING_FACTORY_CODE}).scalar_one()
    content_hash = hashlib.sha256(_canonical({
        "schema_version": base["schema_version"],
        "compiler_contract_version": base["compiler_contract_version"],
        "policy_json": policy_json,
    }).encode("utf-8")).hexdigest()
    new_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    bind.execute(sa.text(
        "INSERT INTO modeling_policy_versions (id, code, version_no, name, status, site_id, process_type, "
        " schema_version, compiler_contract_version, policy_json, content_hash, created_by, published_by, published_at) "
        "VALUES (CAST(:id AS uuid), :code, :no, :name, 'published', :site, :pt, :sv, :cv, CAST(:pj AS jsonb), :h, "
        " :by, 'system', :now)"
    ), {"by": MARKER, "id": new_id, "code": MODELING_FACTORY_CODE, "no": next_no, "name": f"{MODELING_FACTORY_CODE}_V{next_no}",
        "site": base["site_id"], "pt": base["process_type"], "sv": base["schema_version"],
        "cv": base["compiler_contract_version"], "pj": json.dumps(policy_json, ensure_ascii=False), "h": content_hash,
        "now": now})
    bind.execute(sa.text(
        "INSERT INTO modeling_policy_defaults (code, version_id, set_by, set_at) "
        "VALUES (:code, CAST(:id AS uuid), 'system', :now) "
        "ON CONFLICT (code) DO UPDATE SET version_id = EXCLUDED.version_id, set_by = 'system', set_at = EXCLUDED.set_at"
    ), {"code": MODELING_FACTORY_CODE, "id": new_id, "now": now})


SQL_FIND_OURS = "SELECT id FROM modeling_policy_versions WHERE code = :code AND created_by = :marker"
SQL_COUNT_REFS = (
    "SELECT (SELECT count(*) FROM most_worksheets WHERE modeling_policy_version_id = CAST(:id AS uuid)) "
    "     + (SELECT count(*) FROM wi_row_distance_suggestions WHERE modeling_policy_version_id = CAST(:id AS uuid)) "
    "     + (SELECT count(*) FROM ai_parse_jobs WHERE modeling_policy_version_id = CAST(:id AS uuid)) "
    "     + (SELECT count(*) FROM modeling_policy_defaults WHERE code = :code AND version_id <> CAST(:id AS uuid))"
)


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE modeling_policy_defaults IN SHARE ROW EXCLUSIVE MODE"))
    ours = bind.execute(sa.text(SQL_FIND_OURS), {"code": MODELING_FACTORY_CODE, "marker": MARKER}).scalar_one_or_none()
    if ours is None:
        return
    n = bind.execute(sa.text(SQL_COUNT_REFS), {"id": str(ours), "code": MODELING_FACTORY_CODE}).scalar_one()
    if n:
        raise RuntimeError(
            f"v2_0056 downgrade refused: {n} worksheet(s)/suggestion(s) use the ADR-040 policy version, "
            "or the default was already moved to another version. Clear them first."
        )
    prev = bind.execute(sa.text(
        "SELECT id FROM modeling_policy_versions WHERE code = :code AND status = 'published' AND id <> CAST(:id AS uuid) "
        "ORDER BY version_no DESC LIMIT 1"
    ), {"code": MODELING_FACTORY_CODE, "id": str(ours)}).scalar_one()
    bind.execute(sa.text("UPDATE modeling_policy_defaults SET version_id = CAST(:prev AS uuid), set_by = 'system', set_at = NOW() "
                         "WHERE code = :code"), {"prev": str(prev), "code": MODELING_FACTORY_CODE})
    bind.execute(sa.text("DELETE FROM modeling_policy_versions WHERE id = CAST(:id AS uuid)"), {"id": str(ours)})
