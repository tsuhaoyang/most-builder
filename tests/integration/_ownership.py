"""ADR-047 步驟 5b 測試輔助：直接設定工時表擁有者（不經 API）。"""
from __future__ import annotations

import uuid

from sqlalchemy import select, update

from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion


async def set_owner(db_session, worksheet_id: uuid.UUID | str, employee_no: str | None) -> None:
    """把這份工時表的擁有者改成 employee_no（None＝舊資料的 NULL 擁有者）。"""
    pv_id = select(MostWorksheet.process_version_id).where(MostWorksheet.id == uuid.UUID(str(worksheet_id))).scalar_subquery()
    await db_session.execute(update(ProcessVersion).where(ProcessVersion.id == pv_id).values(owner_employee_no=employee_no))
    await db_session.commit()
