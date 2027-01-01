"""工時表存取守門（ADR-047 D4／ADR-019 追記）：擁有者與可見範圍。

規則（Howard 2026-12-28 確認；viewer 讀草稿 2026-12-29 改判；正本與真值表見 `services/v2/access_rules.py`）：

| 工時表狀態 | 擁有者 | admin／approver | analyst | viewer（含無角色） |
|---|---|---|---|---|
| approved／retired | 任意（含 NULL） | 可 | 可 | 可 |
| draft | 有值 | 可 | 只有擁有者本人 | 只有擁有者本人（同 analyst） |
| draft | NULL（舊資料） | 可 | 不可 | 不可 |

無權一律回 404，與「這份工時表不存在」同一個錯誤形狀與訊息，呼叫端分不出兩者（不洩漏存在）。
本守門只處理「看不看得到」；各端點原本的角色門檻（`require_role`）照舊，凍結規則（已核准不可改）也照舊。

用法（兩種，擇一）：
- 路徑帶 `{worksheet_id}` 的端點：`@router.get(..., dependencies=[Depends(worksheet_access)])`。
  放在裝飾器的依賴會排在端點參數之前解析，所以對別人的草稿，不論端點要求什麼角色，一律先回 404。
- 其他參數（`wi_row_id`／`draft_id`／`import_id`／`run_id`）：用下方同名的 `*_access` 依賴；
  body／query 裡的 worksheet_id 在處理函式內呼叫 `require_worksheet`。

背景工作（parse worker、LB 回寫排程）由使用者請求啟動後直接呼叫服務層，不經 HTTP，不走本守門
（不需要系統帳號）。

`tests/unit/test_worksheet_access_routes.py` 走訪路由表：任何帶工時表相關路徑參數的端點沒有宣告
本模組的依賴就失敗。依賴以 `__worksheet_guard__` 屬性標記。
"""
from __future__ import annotations

import uuid

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import NotFoundError
from ddm_v2.models.v2.ai_ops import AiParseRun
from ddm_v2.models.v2.import_staging import ExcelImport
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import WiRow
from ddm_v2.services.v2.access_rules import (
    WorksheetAccess,
    can_see_drafts,
    find_worksheet_access,
    import_visible,
    worksheet_not_found,
)


async def require_worksheet(session: AsyncSession, user: CurrentUser, worksheet_id: uuid.UUID) -> WorksheetAccess:
    access = await find_worksheet_access(session, user, worksheet_id)
    if access is None:
        raise worksheet_not_found(worksheet_id)
    return access


def _guard(fn):
    fn.__worksheet_guard__ = True
    return fn


@_guard
async def worksheet_access(
    worksheet_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> WorksheetAccess:
    """路徑參數 `worksheet_id` 的守門依賴；無權＝404。"""
    return await require_worksheet(session, user, worksheet_id)


# ── 間接存取：用別的 id 摸到工時表資料的端點 ─────────────────────────────────────────

async def require_wi_row(session: AsyncSession, user: CurrentUser, wi_row_id: uuid.UUID) -> WorksheetAccess:
    row = await session.get(WiRow, wi_row_id)
    access = await find_worksheet_access(session, user, row.worksheet_id) if row is not None else None
    if access is None:
        raise NotFoundError(f"wi_row 不存在：{wi_row_id}", detail={"code": ErrorCode.NOT_FOUND, "resource": "wi_row"})
    return access


@_guard
async def wi_row_access(
    wi_row_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> WorksheetAccess:
    return await require_wi_row(session, user, wi_row_id)


@_guard
async def draft_access(
    draft_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> WorksheetAccess:
    """編輯區草稿列（`/worksheet-drafts/{draft_id}`）→ 所屬工時表。"""
    draft = await session.get(WiDraftRow, draft_id)
    access = await find_worksheet_access(session, user, draft.worksheet_id) if draft is not None else None
    # 草稿是個人暫存：工時表核准後也只有擁有者與 approver／admin 摸得到（S1）。
    # viewer 不套這條：編輯區端點一律要 analyst，viewer 由 require_role 回 403（ADR-038）；
    # viewer 對別人的草稿工時表本來就在 find_worksheet_access 被擋（404）
    if access is not None and user.has("analyst") and not can_see_drafts(user, access.owner_employee_no):
        access = None
    if access is None:
        raise NotFoundError(f"草稿列不存在：{draft_id}",
                            detail={"code": ErrorCode.NOT_FOUND, "resource": "worksheet_draft"})
    return access


@_guard
async def import_access(
    import_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> ExcelImport:
    """`/imports/{import_id}…`（含 parse-jobs）→ 匯入批次；不存在與無權同一個 404。"""
    rec = await session.get(ExcelImport, import_id)
    if rec is None or not await import_visible(session, user, rec):
        raise NotFoundError(
            "匯入批次不存在",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "import", "import_id": str(import_id)},
        )
    return rec


@_guard
async def parse_run_access(
    run_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    session: AsyncSession = Depends(get_db_session, scope="function"),
) -> AiParseRun:
    """`/nl-drafts/{run_id}/reviews` → AI 解析紀錄。綁工時表者跟工時表；綁匯入者跟匯入；
    兩者都沒綁的互動式解析：只有建立者本人或 approver／admin（`created_by` 為建立者員編）。"""
    run = await session.get(AiParseRun, run_id)
    ok = run is not None
    if run is not None:
        if run.worksheet_id is not None:
            ok = await find_worksheet_access(session, user, run.worksheet_id) is not None
        elif run.import_id is not None:
            imp = await session.get(ExcelImport, run.import_id)
            ok = imp is not None and await import_visible(session, user, imp)
        else:
            ok = user.has("approver") or run.created_by == user.employee_no
    if run is None or not ok:
        raise NotFoundError(
            f"parse run 不存在：{run_id}",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "parse_run", "run_id": str(run_id)},
        )
    return run
