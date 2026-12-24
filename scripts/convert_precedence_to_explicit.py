"""convert_precedence_to_explicit.py — 把「由排（level）推導前置」的工時表轉成明確前置圖（ADR-046）。

對每份 `precedence_mode='level'` 的工時表（含已核准、已退役的凍結版本）：

1. 用現有 LB 投影算出前置線（level gate → chain → 傳遞縮減；以 wi_row_id 表示）。
2. group（`cub*`）與 atomic（`worker_cub`）原樣保留；`sub*`、level、parent、order、number 清掉（explicit 不用）。
3. 設 `precedence_mode='explicit'`，寫入 `wi_row_predecessors`，重算 content_hash。草稿版本另補一筆 level 驗證紀錄
   （explicit 沒有 R1–R9，核准 gate 才找得到符合目前內容的紀錄）。
4. **逐份比對轉換前後的 LB 匯出**（task 全部欄位＋錯誤碼＋警告碼）。不同 → 這份整份回復（savepoint rollback）、
   不轉、列在「SKIPPED」。凍結版本會轉，是因為匯出等價；不等價就不動。
5. level 本身有錯、投影推不出前置線的工時表（E_LEVEL_INVALID、離散 level 等）：
   - 草稿：轉成 explicit、線為空，列在「LEVEL_INVALID」。這種表轉換前就匯不出去，轉換後使用者在圖上重拉。
   - 已核准／已退役：**不動**，列在「SKIPPED」（凍結版本不能因為轉換就丟掉它的 level 標註；要重標得另存新檔）。
6. wcub（同一個人一口氣做完）的成員必須在同一個 cub（ATOMIC_CROSS_GROUP）。舊 level 資料沒有這個限制：
   - 成員**都沒有 cub**：自動建一個新 cub（編號取該工時表未用的最小值 1..8999），把這些成員放進去，輸出列出
     （「AUTO_CUB」）。匯出會因此多一個 group，所以這種工時表的前後比對放寬為「除 group 欄外相同」。
   - 成員**分散在不同 cub，或只有部分在 cub**：不動，結果列「NEEDS_REVIEW」，請 IE 先到 level 模式改好再轉。

**執行前請先備份資料庫**（`make db-backup`）。轉換不可逆（level 欄位會被清掉），`--apply` 之前先看 dry-run 輸出。

凍結版本不 bump revision（內容的匯出結果沒變；比照 backfill_wi_row_source_text.py）。content_hash 會變
（explicit 的雜湊含模式與線，ADR-046），這是預期的。

預設 dry-run（做完 rollback，印各份的線數與前後 CSV 是否相同），加 `--apply` 才 commit。可重複執行（已是 explicit 的略過）。

用法：
  DATABASE_URL=postgresql+asyncpg://... PYTHONPATH=src python scripts/convert_precedence_to_explicit.py
  DATABASE_URL=postgresql+asyncpg://... PYTHONPATH=src python scripts/convert_precedence_to_explicit.py --worksheet <uuid> [--worksheet <uuid> ...]
  DATABASE_URL=postgresql+asyncpg://... PYTHONPATH=src python scripts/convert_precedence_to_explicit.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from ddm_v2.lb_projection.emit import to_row  # noqa: E402
from ddm_v2.models.v2.worksheet import LevelEntry, MostWorksheet, ProcessVersion, WiRow  # noqa: E402
from ddm_v2.services.v2 import export_service  # noqa: E402
from ddm_v2.services.v2 import precedence_service as precedence  # noqa: E402
from ddm_v2.services.v2.audit_service import log_audit  # noqa: E402
from ddm_v2.services.v2.level_validation_service import validate_and_persist  # noqa: E402
from ddm_v2.services.v2.worksheet_revision import content_hash_from_read, set_content_hash  # noqa: E402
from ddm_v2.services.v2.worksheet_service import read_worksheet  # noqa: E402

ACTOR = "convert_precedence_to_explicit"

CONVERTED = "CONVERTED"
LEVEL_INVALID = "LEVEL_INVALID"
SKIPPED = "SKIPPED"
NEEDS_REVIEW = "NEEDS_REVIEW"
ALREADY = "ALREADY_EXPLICIT"


@dataclass
class Outcome:
    worksheet_id: uuid.UUID
    version_status: str
    rows: int
    result: str
    edges: int = 0
    csv_same: bool | None = None  # None＝沒有可比的（level 有錯／已是 explicit）
    note: str = ""
    auto_cubs: list[tuple[str, str]] = field(default_factory=list)  # (wcub key, 新建的 cub key)


async def _fingerprint(session: AsyncSession, worksheet_id: uuid.UUID, *, ignore_group: bool = False) -> dict[str, Any]:
    """LB 匯出的可比內容：每個 task 的全部欄位、E／W 碼（含列）。與 csv_text 等價但在有 E 碼時也能比。

    `ignore_group`：自動建 cub 的工時表，匯出的 group 欄本來就會不同，比對時略過它（與 csv 全文；csv 只有 group 欄會差）。
    """
    result, _rows = await export_service._project(session, worksheet_id)
    fp = {
        "tasks": [to_row(t) for t in result.tasks],
        "errors": sorted((e.code, e.wi_row_id or "") for e in result.errors),
        "warnings": sorted((w.code, w.wi_row_id or "") for w in result.warnings),
        "csv": result.csv_text,
    }
    return _relax(fp) if ignore_group else fp


def _relax(fp: dict[str, Any]) -> dict[str, Any]:
    """放寬比對：去掉 group 欄與 csv 全文（自動建 cub 的工時表，group 欄本來就會不同）。"""
    return {**fp, "tasks": [{k: v for k, v in t.items() if k != "group"} for t in fp["tasks"]], "csv": ""}


def _plan_atomic_cubs(
    groups: list[Any], atomics: list[Any],
) -> tuple[list[tuple[str, list[uuid.UUID]]], list[tuple[str, str]], list[str]]:
    """回 (補上新 cub 後的 groups[(key, members)], 自動建的 [(wcub, cub)], 要人工處理的 wcub key 清單)。

    成員都沒 cub → 建新 cub（編號取未用最小值）；成員都在同一個 cub → 不動；其餘（分散、或部分有部分沒有）→ 人工。
    """
    out_groups = [(g.key, list(g.members)) for g in groups]
    cub_of = {m: g.key for g in groups for m in g.members}
    used = {int(g.key[3:]) for g in groups if g.key[3:].isdigit()}
    auto: list[tuple[str, str]] = []
    review: list[str] = []
    for a in atomics:
        cubs = {cub_of.get(m) for m in a.members}
        if len(cubs) == 1 and None not in cubs:
            continue
        if cubs == {None}:
            n = next((i for i in range(1, precedence.MAX_KEY_NUMBER + 1) if i not in used), None)
            if n is None:
                review.append(a.key)
                continue
            used.add(n)
            out_groups.append((f"cub{n}", list(a.members)))
            auto.append((a.key, f"cub{n}"))
            continue
        review.append(a.key)
    return out_groups, auto, review


async def convert_worksheet(session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion) -> Outcome:
    n_rows = (await session.execute(select(func.count()).select_from(WiRow).where(WiRow.worksheet_id == ws.id))).scalar_one()
    out = Outcome(ws.id, pv.status, n_rows, CONVERTED)
    async with session.begin_nested() as sp:
        try:
            before = await _fingerprint(session, ws.id)
        except Exception as exc:  # noqa: BLE001  一次性腳本：投影丟例外的表不動，列出來
            await sp.rollback()
            out.result, out.note = SKIPPED, f"轉換前投影失敗：{type(exc).__name__}: {exc}"
            return out
        edges, issue = await precedence.derive_level_edges(session, ws.id)
        if issue is not None and pv.status != "draft":
            await sp.rollback()
            out.result, out.note = SKIPPED, f"凍結版本的 level 有錯（{issue}），不動（要重標請另存新檔）"
            return out
        seq_of = {rid: seq for rid, seq in (await session.execute(
            select(WiRow.id, WiRow.seq_no).where(WiRow.worksheet_id == ws.id))).all()}
        entries = (await session.execute(
            select(LevelEntry.wi_row_id, LevelEntry.countersignature, LevelEntry.worker_cub)
            .where(LevelEntry.worksheet_id == ws.id))).all()
        groups, atomics = precedence.derive_groups_atomics(entries, seq_of, cub_only=True)
        plan_groups, out.auto_cubs, review = _plan_atomic_cubs(groups, atomics)
        if review:
            await sp.rollback()
            out.result = NEEDS_REVIEW
            out.note = f"wcub {','.join(review)} 的成員分散在不同 cub（或只有部分在 cub），不動；請先在 level 模式改好再轉"
            return out
        await precedence.write_explicit(
            session, ws, edges=edges,
            groups=plan_groups, atomics=[(a.key, a.members) for a in atomics])
        out.edges = len(edges)
        if issue is not None:
            out.result, out.note = LEVEL_INVALID, f"level 有錯（{issue}），轉成 explicit、線為空"
        else:
            relaxed = bool(out.auto_cubs)
            if relaxed:  # 轉換前的指紋也要用同一個比法
                before = _relax(before)
            after = await _fingerprint(session, ws.id, ignore_group=relaxed)
            out.csv_same = after == before
            if not out.csv_same:
                await sp.rollback()
                diff = [k for k in before if before[k] != after[k]]
                out.result, out.edges = SKIPPED, 0
                out.note = f"轉換前後匯出不同（{','.join(diff)}），整份回復、不轉"
                return out
        await set_content_hash(session, worksheet_id=ws.id, content_hash=content_hash_from_read(await read_worksheet(session, ws.id)))
        if pv.status == "draft" and ws.level_policy_version_id is not None:
            await validate_and_persist(session, ws.id, trigger="revalidate", actor=ACTOR)
        await log_audit(
            session, entity_type="process_version", entity_id=pv.id, action="precedence_convert",
            from_status=pv.status, to_status=pv.status, actor=ACTOR,
            payload={"worksheet_id": str(ws.id), "result": out.result, "edges": out.edges,
                     "groups": len(plan_groups), "atomics": len(atomics),
                     "auto_cubs": [{"atomic": a, "cub": c} for a, c in out.auto_cubs]},
        )
    return out


async def run(session: AsyncSession, only: list[uuid.UUID]) -> list[Outcome]:
    q = (select(MostWorksheet.id)
         .join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
         .order_by(ProcessVersion.created_at, MostWorksheet.id))
    if only:
        q = q.where(MostWorksheet.id.in_(only))
    ids = list((await session.execute(q)).scalars().all())
    if only and len(ids) != len(set(only)):
        raise SystemExit(f"找不到工時表：{sorted(str(i) for i in set(only) - set(ids))}")
    outcomes: list[Outcome] = []
    for ws_id in ids:  # 每份重新取物件：前一份 savepoint 回復後，session 內的物件可能已過期
        ws = await session.get(MostWorksheet, ws_id, populate_existing=True)
        pv = await session.get(ProcessVersion, ws.process_version_id, populate_existing=True)
        if ws.precedence_mode == precedence.MODE_EXPLICIT:
            n = (await session.execute(select(func.count()).select_from(WiRow).where(WiRow.worksheet_id == ws_id))).scalar_one()
            outcomes.append(Outcome(ws_id, pv.status, n, ALREADY))
            continue
        outcomes.append(await convert_worksheet(session, ws, pv))
    return outcomes


def report(outcomes: list[Outcome], *, apply: bool) -> None:
    print(f"{'APPLY（已 commit）' if apply else 'DRY-RUN（已 rollback，沒有寫入）'}")
    print("提醒：轉換不可逆（level 欄位會被清掉），--apply 前請先備份資料庫（make db-backup）。")
    print(f"{'worksheet_id':36}  {'status':8}  {'rows':>4}  {'edges':>5}  {'csv_same':8}  result")
    for o in outcomes:
        same = "-" if o.csv_same is None else ("yes" if o.csv_same else "NO")
        print(f"{o.worksheet_id!s:36}  {o.version_status:8}  {o.rows:>4}  {o.edges:>5}  {same:8}  {o.result}{'  ' + o.note if o.note else ''}")
    counts: dict[str, int] = {}
    for o in outcomes:
        counts[o.result] = counts.get(o.result, 0) + 1
    print("合計：" + "、".join(f"{k} {v}" for k, v in sorted(counts.items())) + f"（共 {len(outcomes)} 份）")
    auto = [o for o in outcomes if o.auto_cubs]
    if auto:
        print("\nAUTO_CUB（成員都沒有 cub 的 wcub，已自動建新 cub；匯出的 group 欄因此與轉換前不同）：")
        for o in auto:
            print(f"  {o.worksheet_id} ({o.version_status}) " + "、".join(f"{a}→{c}" for a, c in o.auto_cubs))
    for label in (SKIPPED, LEVEL_INVALID, NEEDS_REVIEW):
        listed = [o for o in outcomes if o.result == label]
        if listed:
            print(f"\n{label}：")
            for o in listed:
                print(f"  {o.worksheet_id} ({o.version_status}) {o.note}")


async def main(apply: bool, database_url: str, only: list[uuid.UUID]) -> int:
    if apply:
        print("警告：--apply 會 commit 且不可逆。確認已備份資料庫（make db-backup）。", file=sys.stderr)
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            outcomes = await run(session, only)
            if apply:
                await session.commit()
            else:
                await session.rollback()
    finally:
        await engine.dispose()
    report(outcomes, apply=apply)
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="真的寫入（預設 dry-run，做完 rollback）")
    ap.add_argument("--worksheet", action="append", type=uuid.UUID, default=[], help="只轉這份（可重複）；預設全部")
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="預設讀 DATABASE_URL")
    args = ap.parse_args()
    if not args.database_url:
        ap.error("需要 --database-url 或環境變數 DATABASE_URL")
    sys.exit(asyncio.run(main(args.apply, args.database_url, args.worksheet)))
