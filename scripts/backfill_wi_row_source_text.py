"""backfill_wi_row_source_text.py — 回填 wi_rows 的原話三欄（v2_0064；ADR-038 追記 2026-12-22）。

三欄：`source_text`（原話）、`source_group_key`（同一句的分組鍵）、`source_row_no`（上傳檔列號）。

1. 草稿血緣：依 `wi_draft_rows.committed_wi_row_id` 找到已寫入的列，填入該草稿的原話（Excel 列的 description，
   沒有 Excel 列就用建草稿時存在 parse_snapshot.source_text 的輸入句；兩者都沒有＝人工新增或舊資料，不填）。
2. clone 血緣：依 `wi_rows.source_row_id`（另存新版時指回上一版的列），把上一版的三欄複製給新版的列，
   反覆做直到沒有新增（一版接一版往下傳）。

只填目前為 NULL 的欄位，不覆蓋既有值；草稿血緣只動 `source_row_no IS NULL` 的列（已有列號＝已由新流程寫入，不碰）；可重複執行。

注意：回填會寫入已凍結（已發布）版本的列，且**不 bump revision**。這三欄不進列的 hash，也不影響工時與匯出，
所以不算內容變更；不要為此另存新版或改版本號。預設 dry-run（做完 rollback，印出各類筆數），加 `--apply` 才 commit。

用法：
  DATABASE_URL=postgresql+asyncpg://... PYTHONPATH=src python scripts/backfill_wi_row_source_text.py
  DATABASE_URL=postgresql+asyncpg://... PYTHONPATH=src python scripts/backfill_wi_row_source_text.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from sqlalchemy import select, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from ddm_v2.models.v2.wi_draft import WiDraftRow  # noqa: E402
from ddm_v2.models.v2.worksheet import WiRow  # noqa: E402
from ddm_v2.services.v2.wi_draft_service import draft_source_texts  # noqa: E402

MAX_ROUNDS = 200  # 另存新版的連鎖不會這麼長；超過代表血緣有環，直接停

# 同一欄只在目前為 NULL 時才填；原話與分組鍵一起判斷（有原話才給分組鍵）
SQL_COPY_FROM_PREVIOUS = text(
    """
    UPDATE wi_rows n
       SET source_text = COALESCE(n.source_text, p.source_text),
           source_group_key = COALESCE(n.source_group_key, p.source_group_key),
           source_row_no = COALESCE(n.source_row_no, p.source_row_no)
      FROM wi_rows p
     WHERE n.source_row_id = p.id
       AND p.source_text IS NOT NULL
       AND (n.source_text IS NULL OR n.source_group_key IS NULL OR (n.source_row_no IS NULL AND p.source_row_no IS NOT NULL))
    """
)


async def backfill(session: AsyncSession) -> dict[str, int]:
    """回填並回傳各類筆數（不 commit；呼叫端決定 commit 或 rollback）。"""
    stats = {"committed_drafts": 0, "from_drafts": 0, "draft_no_text": 0, "draft_row_missing": 0, "from_clone": 0,
             "clone_rounds": 0}
    drafts = list(
        (
            await session.execute(
                select(WiDraftRow).where(WiDraftRow.status == "committed", WiDraftRow.committed_wi_row_id.is_not(None))
            )
        ).scalars()
    )
    stats["committed_drafts"] = len(drafts)
    sources = await draft_source_texts(session, drafts)
    for d in drafts:
        src = sources[d.id]
        if not src.text:
            stats["draft_no_text"] += 1
            continue
        res = await session.execute(
            update(WiRow)
            .where(
                WiRow.id == d.committed_wi_row_id,
                WiRow.source_row_no.is_(None),
                (WiRow.source_text.is_(None)) | (WiRow.source_group_key.is_(None)),
            )
            .values(
                source_text=text("COALESCE(source_text, :t)").bindparams(t=src.text),
                source_group_key=text("COALESCE(source_group_key, :g)").bindparams(g=d.group_key),
                source_row_no=text("COALESCE(source_row_no, CAST(:n AS integer))").bindparams(n=src.row_no),
            )
            .execution_options(synchronize_session=False)
        )
        if res.rowcount:
            stats["from_drafts"] += res.rowcount
        else:
            exists = (await session.execute(select(WiRow.id).where(WiRow.id == d.committed_wi_row_id))).first()
            if exists is None:
                stats["draft_row_missing"] += 1
    for _ in range(MAX_ROUNDS):
        n = (await session.execute(SQL_COPY_FROM_PREVIOUS)).rowcount
        if not n:
            break
        stats["from_clone"] += n
        stats["clone_rounds"] += 1
    else:
        raise RuntimeError(f"clone lineage did not settle after {MAX_ROUNDS} rounds (cycle in source_row_id?)")
    stats["rows_total"] = (await session.execute(text("SELECT COUNT(*) FROM wi_rows"))).scalar_one()
    stats["rows_with_source_text"] = (
        await session.execute(text("SELECT COUNT(*) FROM wi_rows WHERE source_text IS NOT NULL"))
    ).scalar_one()
    return stats


async def main(apply: bool, database_url: str) -> int:
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine) as session:
            stats = await backfill(session)
            if apply:
                await session.commit()
            else:
                await session.rollback()
    finally:
        await engine.dispose()
    print(f"{'APPLY（已 commit）' if apply else 'DRY-RUN（已 rollback，沒有寫入）'}")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="真的寫入（預設 dry-run，做完 rollback）")
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="預設讀 DATABASE_URL")
    args = ap.parse_args()
    if not args.database_url:
        ap.error("需要 --database-url 或環境變數 DATABASE_URL")
    sys.exit(asyncio.run(main(args.apply, args.database_url)))
