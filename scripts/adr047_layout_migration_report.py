"""adr047_layout_migration_report.py — ADR-047 D7 遷移（v2_0066）的唯讀報告。

遷移前後都能跑（交易設為 READ ONLY，不寫任何東西）。列出：

- 設置版本數；每版釘住的工時表數（>1 的版本遷移時會複製）。
- 歸區（sku_object_zones）筆數；預期複本數與遷移後預期歸區總數＝原數＋複製的歸區數（僅遷移前列出，遷移後只列實際值）。
- 預計變 stale 的 pending 草稿數：複本工時表的 pending 草稿，計算輸入指紋含釘版 id 與區域 id，遷移後判
  `compute_stale`（確認時系統自動重算，不擋下）。
- 預設治具區域不屬於所釘版本的工時表筆數（遷移對這些不改 default_fixture_zone_id，會記 warning）。
- 未釘版的凍結（approved／retired）工時表筆數（遷移後沒有設置，列上已存的距離值不變）。
- `process_versions.created_by` 為 NULL 的筆數（擁有者回填後仍為 NULL，需 admin 指派）。
- 已遷移的資料庫：另列 `process_version_id` 已填的版本數與孤兒版本數。

用法：
  DATABASE_URL=postgresql+asyncpg://... PYTHONPATH=src python scripts/adr047_layout_migration_report.py
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

_MIG = Path(__file__).resolve().parents[1] / "migrations" / "versions_v2" / "v2_0066_layout_per_worksheet_version.py"


def _load_migration():
    spec = importlib.util.spec_from_file_location("_v2_0066", _MIG)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def collect(conn) -> dict:
    """唯讀蒐集；conn 須已在 READ ONLY 交易內。"""
    scalar = lambda sql: conn.execute(text(sql))  # noqa: E731
    migrated = (await scalar(
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'sku_layout_versions' "
        "AND column_name = 'process_version_id'")).scalar_one() == 1
    versions = [dict(r._mapping) for r in await scalar(
        "SELECT v.id, v.sku_id, v.version_no, v.zone_count, "
        "(SELECT count(*) FROM sku_object_zones oz WHERE oz.layout_version_id = v.id) AS assignments, "
        "(SELECT count(*) FROM most_worksheets m WHERE m.layout_version_id = v.id) AS pinned_worksheets "
        "FROM sku_layout_versions v ORDER BY v.sku_id, v.version_no")]
    out: dict = {
        "migrated": migrated,
        "versions": versions,
        "version_count": len(versions),
        "assignment_total": (await scalar("SELECT count(*) FROM sku_object_zones")).scalar_one(),
        "unpinned_frozen_worksheets": (await scalar(
            "SELECT count(*) FROM most_worksheets m JOIN process_versions pv ON pv.id = m.process_version_id "
            "WHERE m.layout_version_id IS NULL AND pv.status IN ('approved','retired')")).scalar_one(),
        "created_by_null": (await scalar("SELECT count(*) FROM process_versions WHERE created_by IS NULL")).scalar_one(),
    }
    # 預期複製數：每個版本釘住的工時表數 - 1（下限 0）；每份複本帶原版本的歸區
    out["expected_copies"] = sum(max(v["pinned_worksheets"] - 1, 0) for v in versions)
    out["expected_assignment_total_after"] = out["assignment_total"] + sum(
        max(v["pinned_worksheets"] - 1, 0) * v["assignments"] for v in versions)
    if migrated:
        out["versions_with_process_version"] = (await scalar(
            "SELECT count(*) FROM sku_layout_versions WHERE process_version_id IS NOT NULL")).scalar_one()
        out["orphan_versions"] = (await scalar(
            "SELECT count(*) FROM sku_layout_versions WHERE process_version_id IS NULL")).scalar_one()
    out["fixture_zone_mismatch"] = (await scalar(
        "SELECT count(*) FROM most_worksheets m JOIN sku_zones z ON z.id = m.default_fixture_zone_id "
        "WHERE m.layout_version_id IS NOT NULL AND z.layout_version_id <> m.layout_version_id")).scalar_one()
    # 與遷移本身用同一個分組函式，檢查遷移會做什麼（遷移後會是 0 份複製）
    mig = _load_migration()
    vrows = [mig.VersionRow(v["id"], v["sku_id"], v["version_no"]) for v in versions]
    pins = [mig.PinRow(r.id, r.process_version_id, r.sku_id, r.layout_version_id, r.created_at, r.status)
            for r in await scalar(
        "SELECT m.id, m.process_version_id, pv.sku_id, m.layout_version_id, m.created_at, pv.status FROM most_worksheets m "
        "JOIN process_versions pv ON pv.id = m.process_version_id WHERE m.layout_version_id IS NOT NULL")]
    plan = mig.plan_backfill(vrows, pins)
    out["plan_copies"] = len(plan.copies)
    copy_ws = [c.worksheet_id for c in plan.copies]
    out["stale_pending_drafts"] = (await conn.execute(
        text("SELECT count(*) FROM wi_draft_rows WHERE status = 'pending' AND worksheet_id = ANY(:ws)"),
        {"ws": copy_ws})).scalar_one() if copy_ws else 0
    return out


def render(r: dict) -> str:
    lines = [f"ADR-047 遷移報告（{'已套用 v2_0066' if r['migrated'] else '遷移前'}）",
             f"設置版本數: {r['version_count']}", "每版釘住的工時表數（版本 id 前 8 碼 / SKU 內版本號 / 歸區筆數 / 釘住數）:"]
    for v in r["versions"]:
        lines.append(f"  {str(v['id'])[:8]}  v{v['version_no']}  歸區 {v['assignments']}  釘住 {v['pinned_worksheets']}")
    lines += [f"歸區筆數: {r['assignment_total']}"]
    if not r["migrated"]:   # 遷移後這三項已無意義（複本已建立），只列實際值
        lines += [f"預期複製的版本數: {r['expected_copies']}（分組函式算出 {r['plan_copies']}）",
                  f"遷移後預期歸區總數（原數＋複製數）: {r['expected_assignment_total_after']}",
                  f"預計變 stale（compute_stale，確認時自動重算、不擋下）的 pending 草稿數: {r['stale_pending_drafts']}"]
    lines += [f"預設治具區域不屬於所釘版本的工時表: {r['fixture_zone_mismatch']}",
              f"未釘版的凍結工時表: {r['unpinned_frozen_worksheets']}",
              f"process_versions.created_by 為 NULL: {r['created_by_null']}"]
    if r["migrated"]:
        lines += [f"已填 process_version_id 的版本: {r['versions_with_process_version']}",
                  f"孤兒版本（NULL）: {r['orphan_versions']}"]
    return "\n".join(lines)


async def main(database_url: str) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            report = await collect(conn)
            await conn.rollback()
    finally:
        await engine.dispose()
    print(render(report))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="預設讀 DATABASE_URL")
    a = ap.parse_args()
    if not a.database_url:
        ap.error("需要 --database-url 或環境變數 DATABASE_URL")
    asyncio.run(main(a.database_url))
    sys.exit(0)
