"""工時表可見範圍規則（ADR-047 D4／ADR-019 追記）：純規則，不依賴 FastAPI，服務層與路由層共用。

| 工時表狀態 | 擁有者 | admin／approver | analyst | viewer（含無角色） |
|---|---|---|---|---|
| approved／retired | 任意（含 NULL） | 可 | 可 | 可 |
| draft | 有值 | 可 | 只有擁有者本人 | 可（唯讀；寫入由各端點的角色門檻擋） |
| draft | NULL（舊資料） | 可 | 不可 | 不可 |

編輯區的未確認草稿另有一層（`can_see_drafts`）：不隨工時表核准公開，只有擁有者與 approver／admin 看得到。

FastAPI 依賴（`worksheet_access` 等）在 `ddm_v2.auth.worksheet_access`。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import NotFoundError
from ddm_v2.models.v2.import_staging import ExcelImport
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion

if TYPE_CHECKING:
    from ddm_v2.auth.deps import CurrentUser


def can_access(user: CurrentUser, status: str, owner_employee_no: str | None) -> bool:
    """純函式真值表（unit 測試直接打這裡）。status 取 `process_versions.status`。"""
    if user.has("approver"):  # approver、admin
        return True
    if status != "draft":  # approved／retired：所有人可讀（寫入由各端點規則擋）
        return True
    if owner_employee_no is None:  # 舊資料草稿：待 admin 指派，只有 approver／admin
        return False
    if not user.has("analyst"):  # viewer：可讀全部有擁有者的草稿
        return True
    return owner_employee_no == user.employee_no


def can_see_drafts(user: CurrentUser, owner_employee_no: str | None) -> bool:
    """編輯區「未確認草稿」本身的可見性：擁有者或 approver／admin。

    與工時表狀態無關：核准、退役後草稿也不公開給其他 analyst（草稿是個人暫存，含 Excel 原話與 AI 解析）。
    """
    if user.has("approver"):
        return True
    return owner_employee_no is not None and owner_employee_no == user.employee_no


def visibility_clause(user: CurrentUser) -> Any:
    """`can_access` 的 SQL 版（清單過濾用；欄位取 ProcessVersion）。兩者必須同語意，unit 測試對照。"""
    if user.has("approver"):
        return true()
    owner_ok = ProcessVersion.owner_employee_no.is_not(None)
    if user.has("analyst"):
        owner_ok = ProcessVersion.owner_employee_no == user.employee_no
    return or_(ProcessVersion.status != "draft", and_(ProcessVersion.owner_employee_no.is_not(None), owner_ok))


def worksheet_not_found(worksheet_id: uuid.UUID | str) -> NotFoundError:
    """「不存在」與「無權」共用的唯一錯誤形狀（與 worksheet 服務層既有的 404 相同）。"""
    return NotFoundError(
        f"worksheet 不存在：{worksheet_id}",
        detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet", "worksheet_id": str(worksheet_id)},
    )


@dataclass(frozen=True)
class WorksheetAccess:
    """已授權的工時表（守門通過後給端點用）。"""

    worksheet_id: uuid.UUID
    process_version_id: uuid.UUID
    sku_id: uuid.UUID
    status: str
    owner_employee_no: str | None


async def find_worksheet_access(
    session: AsyncSession, user: CurrentUser, worksheet_id: uuid.UUID
) -> WorksheetAccess | None:
    """存在且有權 → WorksheetAccess；不存在或無權 → None（呼叫端自己選 404 的形狀）。"""
    row = (
        await session.execute(
            select(MostWorksheet.id, ProcessVersion.id, ProcessVersion.sku_id, ProcessVersion.status,
                   ProcessVersion.owner_employee_no)
            .join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
            .where(MostWorksheet.id == worksheet_id)
        )
    ).one_or_none()
    if row is None or not can_access(user, row[3], row[4]):
        return None
    return WorksheetAccess(worksheet_id=row[0], process_version_id=row[1], sku_id=row[2], status=row[3],
                           owner_employee_no=row[4])


async def import_visible(session: AsyncSession, user: CurrentUser, rec: ExcelImport) -> bool:
    """匯入批次是個人暫存（含原始 Excel）：上傳者或 approver／admin；有綁工時表時，工時表也要看得到。"""
    if not (user.has("approver") or (rec.imported_by is not None and rec.imported_by == user.employee_no)):
        return False
    if rec.worksheet_id is not None and await find_worksheet_access(session, user, rec.worksheet_id) is None:
        return False
    return True
