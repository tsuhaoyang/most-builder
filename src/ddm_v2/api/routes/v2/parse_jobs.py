"""L4：批次 parse-jobs API（附掛 imports；不改 map/submit）。

POST   /api/v2/imports/{import_id}/parse-jobs
GET    /api/v2/imports/{import_id}/parse-jobs/{job_id}
GET    /api/v2/imports/{import_id}/parse-jobs/{job_id}/items   逐列結果（ADR-038 W5）
POST   /api/v2/imports/{import_id}/parse-jobs/{job_id}/tick
POST   /api/v2/imports/{import_id}/parse-jobs/{job_id}/cancel
"""
from __future__ import annotations

import uuid
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser, current_user, require_role
from ddm_v2.auth.worksheet_access import import_access
from ddm_v2.database import get_db_session
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import (
    ConflictError,
    NotFoundError,
    RateLimitedError,
    ServiceUnavailableError,
    ValidationError,
)
from ddm_v2.services.v2 import parse_job_service as svc
from ddm_v2.services.v2 import synonym_service as syn_svc
from ddm_v2.services.v2 import wi_draft_service as drafts_svc
from ddm_v2.services.v2.access_rules import worksheet_not_found
from ddm_v2.services.v2.worksheet_service import NotEditable, WorksheetNotFound

router = APIRouter(prefix="/api/v2/imports", tags=["v2-parse-jobs"])


class ParseJobCreateIn(BaseModel):
    rule_set_code: str = Field(..., min_length=1)
    idempotency_key: str | None = None
    bundle_code: str | None = None


class TickIn(BaseModel):
    limit: int = Field(default=1, ge=1, le=4)
    worker_id: str | None = None


@router.post("/{import_id}/parse-jobs", status_code=201, dependencies=[Depends(import_access)])
async def create_parse_job(
    import_id: UUID,
    payload: ParseJobCreateIn,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    actor: CurrentUser = Depends(require_role("analyst")),
) -> dict:
    try:
        return await svc.create_parse_job(
            session,
            import_id=import_id,
            rule_set_code=payload.rule_set_code,
            requested_by=actor.employee_no,
            idempotency_key=payload.idempotency_key,
            bundle_code=payload.bundle_code,
        )
    except svc.ImportNotFound:
        raise NotFoundError(
            "匯入批次不存在",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "import", "import_id": str(import_id)},
        ) from None
    except svc.JobQuotaExceeded as exc:
        msg = str(exc)
        raise RateLimitedError(
            msg,
            detail={"code": ErrorCode.RATE_LIMITED},
        ) from None
    except svc.TargetRuleSetMismatch as exc:
        raise ConflictError(
            str(exc), detail={"code": ErrorCode.CONFLICT, "field": "rule_set_code", "expected": exc.expected}
        ) from None
    except WorksheetNotFound as exc:
        raise worksheet_not_found(str(exc)) from None
    except NotEditable as exc:
        raise ConflictError(str(exc), detail={"code": ErrorCode.CONFLICT}) from None
    except drafts_svc.TooManyDrafts as exc:
        raise ValidationError(
            str(exc), detail={"code": ErrorCode.VALIDATION_ERROR, "field": "items", "max": drafts_svc.MAX_DRAFTS_PER_WORKSHEET}
        ) from None
    except svc.NoStagedRows:
        raise ValidationError(
            "無可用暫存列（需先 map 且含 description）",
            detail={
                "code": ErrorCode.VALIDATION_ERROR,
            },
        ) from None
    except syn_svc.RuleSetNotFound:
        msg = f"rule set 不存在：{payload.rule_set_code}"
        raise NotFoundError(
            msg,
            detail={
                "code": ErrorCode.NOT_FOUND,
                "resource": "rule_set",
                "rule_set_code": payload.rule_set_code,
            },
        ) from None
    except RuntimeError as exc:
        msg = str(exc)
        raise ServiceUnavailableError(
            msg,
            detail={"code": ErrorCode.SERVICE_UNAVAILABLE},
        ) from None


@router.get("/{import_id}/parse-jobs/{job_id}", dependencies=[Depends(import_access)])
async def get_parse_job(
    import_id: UUID,
    job_id: UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(current_user),
) -> dict:
    try:
        return await svc.get_job(session, import_id=import_id, job_id=job_id)
    except svc.JobNotFound:
        raise NotFoundError(
            "parse job 不存在",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "parse_job", "job_id": str(job_id)},
        ) from None


@router.get("/{import_id}/parse-jobs/{job_id}/items", dependencies=[Depends(import_access)])
async def list_parse_job_items(
    import_id: UUID,
    job_id: UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(require_role("analyst")),
) -> dict:
    """逐列結果（ADR-038 W5；含匯入描述，analyst 以上）：`has_drafts=false` 的列要在畫面上列出並可「建空白草稿」。"""
    try:
        items = await svc.list_items(session, import_id=import_id, job_id=job_id)
    except svc.JobNotFound:
        raise NotFoundError(
            "parse job 不存在",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "parse_job", "job_id": str(job_id)},
        ) from None
    return {"job_id": str(job_id), "items": items}


@router.post("/{import_id}/parse-jobs/{job_id}/tick", dependencies=[Depends(import_access)])
async def tick_parse_job(
    import_id: UUID,
    job_id: UUID,
    payload: TickIn | None = None,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    actor: CurrentUser = Depends(require_role("analyst")),
) -> dict:
    """處理最多 limit 筆（≤4）。rule_set／bundle 一律用 job 建立時 pin 的值。"""
    body = payload or TickIn()
    try:
        return await svc.tick_job(
            session,
            import_id=import_id,
            job_id=job_id,
            limit=body.limit,
            # 每次 tick 一個獨立的 lease owner：同一人同時 tick 兩次，也分得出誰持有哪一列（W3b 逐列交易）
            worker_id=body.worker_id or f"api:{actor.employee_no}:{uuid.uuid4().hex[:8]}",
        )
    except svc.JobNotFound:
        raise NotFoundError(
            "parse job 不存在",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "parse_job", "job_id": str(job_id)},
        ) from None
    except syn_svc.RuleSetNotFound as exc:
        msg = f"pinned rule set 不存在：{exc}"
        raise NotFoundError(
            msg,
            detail={"code": ErrorCode.NOT_FOUND, "resource": "rule_set", "rule_set_code": str(exc)},
        ) from None
    except RuntimeError as exc:
        msg = str(exc)
        raise ServiceUnavailableError(
            msg,
            detail={"code": ErrorCode.SERVICE_UNAVAILABLE},
        ) from None


@router.post("/{import_id}/parse-jobs/{job_id}/cancel", dependencies=[Depends(import_access)])
async def cancel_parse_job(
    import_id: UUID,
    job_id: UUID,
    session: AsyncSession = Depends(get_db_session, scope="function"),
    _: CurrentUser = Depends(require_role("analyst")),
) -> dict:
    try:
        return await svc.request_cancel(session, import_id=import_id, job_id=job_id)
    except svc.JobNotFound:
        raise NotFoundError(
            "parse job 不存在",
            detail={"code": ErrorCode.NOT_FOUND, "resource": "parse_job", "job_id": str(job_id)},
        ) from None
