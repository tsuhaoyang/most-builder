"""指派（或列出待指派的）工時表擁有者（ADR-047 D4／步驟 5b）。

⚠️ 先備份：`make db-backup`。正式庫跑 --apply 前一定要備份；這支會改 `process_versions.owner_employee_no`
（不做使用者轉讓是產品規則，這支是 admin 處理舊資料用的後門，不是一般功能）。

背景：5b 起，草稿工時表只有擁有者與 approver／admin 看得到；擁有者為 NULL 的舊資料草稿只有 approver／admin 看得到。
v2_0066 已用 `created_by` 回填，剩下 `created_by` 也是 NULL 的才需要這支。

    # 列出擁有者是 NULL 的工時表（只讀）
    PYTHONPATH=src DATABASE_URL=... python scripts/assign_worksheet_owner.py
    # 預覽（整段照做後回滾）／實際指派
    PYTHONPATH=src DATABASE_URL=... python scripts/assign_worksheet_owner.py --worksheet <工時表 id> --owner <員編>
    PYTHONPATH=src DATABASE_URL=... python scripts/assign_worksheet_owner.py --worksheet <工時表 id> --owner <員編> --apply

預設 dry-run；加 --apply 才提交。擁有者必須是 app_users 裡存在、啟用且至少 analyst 角色的員編；指派寫一筆 workflow_audit_log
（action=assign_owner）。冪等：擁有者已經是該員編就什麼都不做。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import uuid

from sqlalchemy import select

from ddm_v2.auth.deps import ROLE_ORDER
from ddm_v2.database import get_session_maker
from ddm_v2.models.v2.auth import AppUser
from ddm_v2.models.v2.org import Sku
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
from ddm_v2.services.v2.audit_service import log_audit

ACTOR = "script:assign_worksheet_owner"


async def _list_null_owners(s) -> int:
    rows = (await s.execute(
        select(MostWorksheet.id, ProcessVersion.version_no, ProcessVersion.status, ProcessVersion.created_by, Sku.sku_code)
        .join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
        .join(Sku, Sku.id == ProcessVersion.sku_id)
        .where(ProcessVersion.owner_employee_no.is_(None)).order_by(Sku.sku_code, ProcessVersion.created_at)
    )).all()
    print(f"擁有者為 NULL 的工時表：{len(rows)} 份（草稿者只有 approver／admin 看得到）")
    for ws_id, ver, status, created_by, sku in rows:
        print(f"  {ws_id}  {sku} {ver}  {status}  created_by={created_by}")
    return len(rows)


async def assign(s, worksheet_id: uuid.UUID, owner: str) -> int:
    user = (await s.execute(select(AppUser).where(AppUser.employee_no == owner))).scalar_one_or_none()
    if user is None or not user.is_active:
        print(f"錯誤：員編 {owner} 不存在或已停用（app_users）", file=sys.stderr)
        return 2
    if max((ROLE_ORDER.get(r, 0) for r in (user.roles or [])), default=0) < ROLE_ORDER["analyst"]:
        # viewer 不能編輯，指派過去的草稿工時表只會變成沒人改得動的孤兒
        print(f"錯誤：員編 {owner} 的角色是 {user.roles or ['viewer']}，擁有者至少要 analyst", file=sys.stderr)
        return 2
    pv = (await s.execute(
        select(ProcessVersion).join(MostWorksheet, MostWorksheet.process_version_id == ProcessVersion.id)
        .where(MostWorksheet.id == worksheet_id).with_for_update()
    )).scalar_one_or_none()
    if pv is None:
        print(f"錯誤：工時表 {worksheet_id} 不存在", file=sys.stderr)
        return 2
    if pv.owner_employee_no == owner:
        print(f"{worksheet_id} 的擁有者已經是 {owner}，不變")
        return 0
    before = pv.owner_employee_no
    pv.owner_employee_no = owner
    await log_audit(s, entity_type="process_version", entity_id=pv.id, action="assign_owner", from_status=pv.status,
                    to_status=pv.status, actor=ACTOR, comment=f"owner {before} -> {owner}",
                    payload={"worksheet_id": str(worksheet_id), "before": before, "after": owner})
    print(f"{worksheet_id} ({pv.version_no}, {pv.status}) 擁有者 {before} -> {owner}")
    return 0


async def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--worksheet", type=uuid.UUID, help="工時表 id")
    ap.add_argument("--owner", help="新擁有者員編")
    ap.add_argument("--apply", action="store_true", help="實際提交（預設 dry-run，整段照做後回滾）")
    args = ap.parse_args(argv)
    if bool(args.worksheet) != bool(args.owner):
        ap.error("--worksheet 與 --owner 要一起給")
    async with get_session_maker()() as s:
        if args.worksheet is None:
            await _list_null_owners(s)
            await s.rollback()
            return 0
        rc = await assign(s, args.worksheet, args.owner)
        if rc == 0 and args.apply:
            await s.commit()
            print("已提交")
        else:
            await s.rollback()
            print("dry-run：已回滾（加 --apply 才寫入）" if rc == 0 else "已回滾")
        return rc


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
