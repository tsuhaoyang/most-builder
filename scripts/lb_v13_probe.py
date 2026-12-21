#!/usr/bin/env python3
"""lb_v13_probe.py — 把 MOST 匯出的 task CSV 餵給 LB master 的真程式（ADR-044 驗收關卡）。

兩階段，因為 MOST 與 LB 各用自己的 venv：

  1) 產 CSV（MOST venv，PYTHONPATH=src）：
       PYTHONPATH=src .venv/bin/python scripts/lb_v13_probe.py emit OUTDIR
         [--db-url postgresql+asyncpg://…/ddm_accept --worksheet UUID ...]
     OUTDIR 會有：
       golden.csv     黃金 fixture 的投影（docs/lb-integration/fixtures/server_node_tasks.expected.csv 的副本）
       synthetic.csv  自建：同一 cub 混 Q（frequency 1 與 3）＋ 三種 General 角色 ＋ 機台 ＋ wcub ＋ 釘站
       ws-<uuid>.csv  --db-url／--worksheet 給的工時表（唯讀：只 SELECT，session 一律 rollback）

  2) 餵 LB（LB venv，環境變數 LB_REPO_DIR 指 LB repo；沒有就印提示退出）：
       LB_REPO_DIR=/home/howard/workspace/lb_wt_e2e /tmp/lb-v13/.venv/bin/python scripts/lb_v13_probe.py check OUTDIR/*.csv
     每份 CSV 跑：
       (a) infrastructure.csv.csv_service.CSVService.process_uploaded_file（上傳解析）
       (b) optimization.io.reader.read_problem_from_csv（TaskDetail 建構，含 machine 規則）
           → quantity.policy.validate_quantity_contract（MULTI_LINE）
           → grouping.group_validator.GroupValidator.validate／validate_atomic_groups
           → general_task.processor.extract_general_tasks（General 字典分類與結構檢查）
       (c) 站號：同一 group 的成員 fixed_station 必須相同（LB 無檢查，這是 MOST 擋的 E_GROUP_PINNED_CONFLICT，這裡複驗）
     任何一項拒收 → 該檔 REJECT、結束碼 1。

不 commit 資料；不寫 DB。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

DEFAULT_LB_DIRS = ("/home/howard/workspace/lb_wt_e2e",)


# ───────────────────────── emit（MOST 端）─────────────────────────

def _synthetic_rows():
    from ddm_v2.lb_projection.models import ProjectionRow

    def row(n, **kw):
        return ProjectionRow.model_validate({
            "wi_row_id": f"00000000-0000-4000-8000-{n:012d}",
            "seq_no": n,
            "key_parts": kw.pop("key_parts", "P"),
            "sub_activity": kw.pop("sub_activity", f"站{n}"),
            "frequency": kw.pop("frequency", 1),
            "cycle": {
                "seq_kind": kw.pop("seq", "GM"),
                "x_seconds": kw.pop("x_seconds", 0),
                "total_tmu": kw.pop("total", 20 + n),
                "narrative_en": kw.pop("narrative_en", f"do step {n}"),
            },
            "level": {"ascription": "main", "level": "1", **kw.pop("level", {})},
            "lb_tags": kw.pop("lb_tags", {}),
        })

    sub = {"ascription": None, "level": None}
    return [
        # 三種 General 角色（無前置、Q=1、human、無 cub）
        row(1, narrative_en="take chassis from cart onto conveyor",
            lb_tags={"is_general": True, "general_role": "take_unit", "action_type": "take"}),
        row(2, narrative_en="read the barcode label",
            lb_tags={"is_general": True, "general_role": "scanner", "action_type": "scan"}),
        row(3, narrative_en="push the unit",
            lb_tags={"is_general": True, "general_role": "transport", "action_type": "transport"}),
        # cub7：frequency 1、3、3、8 混在同一 cub（→ 依 Q 分 segment、全 once）
        row(4, level={"countersignature": "cub7", "order": 1}, narrative_en="place bracket"),
        row(5, frequency=3, level={"countersignature": "cub7", "order": 2, **sub}, narrative_en="fasten screw"),
        row(6, frequency=3, level={"countersignature": "cub7", "order": 3, **sub}, narrative_en="fasten second screw"),
        row(7, frequency=8, level={"countersignature": "cub7", "order": 4, **sub}, narrative_en="insert module"),
        # cub9：IE 自標 segment、其中一個 Q>1
        row(8, level={"countersignature": "cub9", "order": 1}, lb_tags={"segment": "dimm"}, narrative_en="pick dimm"),
        row(9, frequency=4, level={"countersignature": "cub9", "order": 2, **sub},
            lb_tags={"segment": "dimm"}, narrative_en="seat dimm"),
        # 機台（Q=1、不在 wcub）、wcub 成員（Q=1）、釘站、離線
        row(10, seq="CM", x_seconds=3.0, lb_tags={"machine_unattended": True}, narrative_en="machine cycle"),
        row(11, lb_tags={"worker_cub": "wcub5"}, narrative_en="hold part"),
        row(12, lb_tags={"worker_cub": "wcub5"}, narrative_en="screw part"),
        row(13, lb_tags={"station_pin": 2}, narrative_en="pinned step"),
        row(14, lb_tags={"offline": True}, narrative_en="offline prep"),
    ]


def _emit_one(outdir: Path, name: str, result) -> None:
    errs = [e.code for e in result.errors]
    if errs:
        print(f"  {name}: MOST 自己就擋匯出 {sorted(set(errs))}（不產 CSV）")
        return
    (outdir / name).write_text(result.csv_text, encoding="utf-8", newline="")
    warns = sorted({w.code for w in result.warnings})
    print(f"  {name}: {len(result.tasks)} 列；MOST 警告 {warns}")


async def _emit_worksheets(outdir: Path, db_url: str, ids: list[str]) -> None:
    import uuid

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from ddm_v2.lb_projection.adapter import rows_from_worksheet
    from ddm_v2.lb_projection.project import project_rows
    from ddm_v2.services.v2.worksheet_service import read_worksheet

    engine = create_async_engine(db_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        for wid in ids:
            async with maker() as session:
                try:
                    # 唯讀：read_worksheet 只 SELECT；結束一律 rollback，不 commit
                    data = await read_worksheet(session, uuid.UUID(wid))
                    rows = rows_from_worksheet(data)
                    slot = {r.wi_row_id: r.cycle.slot_inputs for r in rows if r.cycle.slot_inputs}
                    result = project_rows(rows, slot_inputs_by_row=slot)
                finally:
                    await session.rollback()
            _emit_one(outdir, f"ws-{wid}.csv", result)
    finally:
        await engine.dispose()


def cmd_emit(args) -> int:
    from ddm_v2.lb_projection.adapter import load_fixture
    from ddm_v2.lb_projection.project import project_rows

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parent.parent if Path(__file__).parent.name == "scripts" else Path.cwd()
    fixture = repo / "docs/lb-integration/fixtures/server_node_worksheet.json"
    golden_csv = repo / "docs/lb-integration/fixtures/server_node_tasks.expected.csv"
    print("emit →", outdir)
    if golden_csv.exists():
        shutil.copyfile(golden_csv, outdir / "golden.csv")
        print(f"  golden.csv: 複製 {golden_csv.name}")
        if fixture.exists():  # 順便確認 fixture 現在投影出的 CSV 與 expected 相同
            rows, _meta = load_fixture(fixture)
            res = project_rows(rows)
            same = res.csv_text == golden_csv.read_text(encoding="utf-8")
            print(f"  （fixture 重新投影 {'與 expected 逐字相同' if same else '與 expected 不同！'}）")
    _emit_one(outdir, "synthetic.csv", project_rows(_synthetic_rows()))
    if args.worksheet:
        if not args.db_url:
            print("--worksheet 需要 --db-url", file=sys.stderr)
            return 2
        asyncio.run(_emit_worksheets(outdir, args.db_url, args.worksheet))
    return 0


# ───────────────────────── check（LB 端）─────────────────────────

def _find_lb() -> Path | None:
    cand = [os.environ.get("LB_REPO_DIR", "")] if os.environ.get("LB_REPO_DIR") else []
    for p in cand:
        if p and (Path(p) / "src").is_dir():
            return Path(p)
    return None


def cmd_check(args) -> int:
    lb = _find_lb()
    if lb is None:
        print("SKIP：請設環境變數 LB_REPO_DIR 指向 LB repo（例：/home/howard/workspace/lb_wt_e2e），"
              "並用裝好 LB 依賴的 python 執行（例：/tmp/lb-v13/.venv/bin/python）。LB repo 不存在，不檢查。")
        return 0
    for sub in ("src", "middle-earth-pkg/src"):
        d = lb / sub
        if d.is_dir():
            sys.path.insert(0, str(d))

    from infrastructure.csv.csv_service import CSVService
    from optimization.features.general_task.classifier import is_general_part
    from optimization.features.general_task.processor import extract_general_tasks
    from optimization.features.grouping.group_validator import GroupValidator
    from optimization.features.quantity.policy import validate_quantity_contract
    from optimization.io.reader import read_problem_from_csv

    failed = 0
    for path in args.csv:
        p = Path(path)
        data = p.read_bytes()
        print(f"\n=== {p.name}（{len(data.splitlines()) - 1} 列）")
        try:
            # (a) 上傳解析
            rows, summary = CSVService().process_uploaded_file(data, p.name)
            print(f"  (a) CSVService.process_uploaded_file: OK，收 {len(rows)} 列")

            # (b) 求解前檢查。reader 會在檔案旁建 backup/，所以複製到暫存目錄讀
            with tempfile.TemporaryDirectory() as tmp:
                tmp_csv = Path(tmp) / "tasks.csv"
                tmp_csv.write_bytes(data)
                problem = read_problem_from_csv(str(tmp_csv), csv_bytes=data)
            tasks, gmap, amap = problem.tasks, problem.group_map, problem.atomic_group_map
            print(f"  (b) read_problem_from_csv: OK（TaskDetail 含 machine 規則）{len(tasks)} tasks，"
                  f"group {len(gmap)}、atomic {len(amap)}")
            validate_quantity_contract(tasks, gmap, mode="MULTI_LINE")
            print("      validate_quantity_contract(MULTI_LINE): OK")
            GroupValidator().validate(gmap, tasks)
            GroupValidator().validate_atomic_groups(amap, gmap, tasks)
            print("      GroupValidator.validate / validate_atomic_groups: OK")
            _pruned, gen = extract_general_tasks(problem)
            n_gen = sum(1 for t in tasks.values() if is_general_part(t.part_id))
            print(f"      extract_general_tasks: OK（General 列 {n_gen}）{type(gen).__name__}")

            # (c) 同 group 站號一致（MOST 的 E_GROUP_PINNED_CONFLICT 複驗）
            bad = {}
            for g, ids in gmap.items():
                pins = {(tasks[i].fixed_station or "").strip() for i in ids} - {""}
                if len(pins) > 1:
                    bad[g] = sorted(pins)
            if bad:
                raise ValueError(f"同一 group 釘在不同站：{bad}")
            pinned = sorted(i for i, t in tasks.items() if (t.fixed_station or "").strip())
            print(f"  (c) 同 group 站號一致: OK（有釘站的 task：{pinned}）")
            print("  → ACCEPT")
        except Exception as exc:  # noqa: BLE001 — 探針：任何例外都算拒收並印出
            failed += 1
            print(f"  → REJECT  {type(exc).__name__}: {str(exc)[:600]}")
    print(f"\n結果：{len(args.csv) - failed}/{len(args.csv)} 份通過，拒收 {failed}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("emit", help="（MOST venv）產 CSV")
    e.add_argument("outdir")
    e.add_argument("--db-url")
    e.add_argument("--worksheet", action="append", default=[])
    c = sub.add_parser("check", help="（LB venv）餵 LB master 程式")
    c.add_argument("csv", nargs="*")
    args = ap.parse_args()
    return cmd_emit(args) if args.cmd == "emit" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
