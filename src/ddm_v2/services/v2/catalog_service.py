"""目錄/結構服務：Site→Product→Sku→（建立）工序表。停用＝is_active=false（軟）。"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.auth.deps import CurrentUser
from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError, NotFoundError
from ddm_v2.models.v2.org import Product, Site, Sku
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
from ddm_v2.services.v2.access_rules import visibility_clause
from ddm_v2.services.v2.policy_service import (
    get_default_level_policy,
    get_default_modeling_policy,
)
from ddm_v2.services.v2.rule_set_service import get_active_rule_set


def _site(s: Site) -> dict[str, Any]:
    return {"id": s.id, "external_code": s.external_code, "name_zh": s.name_zh, "name_en": s.name_en, "is_active": s.is_active}


def _product(p: Product) -> dict[str, Any]:
    return {"id": p.id, "site_id": p.site_id, "external_code": p.external_code, "name_zh": p.name_zh,
            "name_en": p.name_en, "description": p.description, "is_active": p.is_active}


def _sku(s: Sku) -> dict[str, Any]:
    return {"id": s.id, "product_id": s.product_id, "sku_code": s.sku_code, "name_zh": s.name_zh,
            "name_en": s.name_en, "is_active": s.is_active}


async def list_sites(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(select(Site).order_by(Site.name_zh))).scalars().all()
    return [_site(s) for s in rows]


async def list_products(session: AsyncSession, site_id: uuid.UUID | None) -> list[dict]:
    q = select(Product).order_by(Product.name_zh)
    if site_id:
        q = q.where(Product.site_id == site_id)
    return [_product(p) for p in (await session.execute(q)).scalars().all()]


async def create_product(session: AsyncSession, payload) -> dict:
    if await session.get(Site, payload.site_id) is None:
        raise NotFoundError(f"site 不存在：{payload.site_id}")
    if payload.external_code:
        dup = (await session.execute(select(Product).where(Product.external_code == payload.external_code))).scalar_one_or_none()
        if dup:
            raise ConflictError(f"external_code 已存在：{payload.external_code}")
    p = Product(id=uuid.uuid4(), site_id=payload.site_id, name_zh=payload.name_zh,
                external_code=payload.external_code, name_en=payload.name_en, description=payload.description)
    try:
        async with session.begin_nested():  # 並發建同一個 external_code：唯一約束兜底，回 409
            session.add(p)
            await session.flush()
    except IntegrityError:
        raise ConflictError(f"external_code 已存在：{payload.external_code}") from None
    return _product(p)


async def update_product(session: AsyncSession, product_id: uuid.UUID, patch) -> dict:
    p = await session.get(Product, product_id)
    if p is None:
        raise NotFoundError(f"product 不存在：{product_id}")
    if patch.name_zh is not None:
        p.name_zh = patch.name_zh
    if patch.name_en is not None:
        p.name_en = patch.name_en
    if patch.description is not None:
        p.description = patch.description
    if patch.is_active is not None:
        p.is_active = patch.is_active
    await session.flush()
    return _product(p)


async def list_skus(session: AsyncSession, product_id: uuid.UUID | None) -> list[dict]:
    q = select(Sku).order_by(Sku.sku_code)
    if product_id:
        q = q.where(Sku.product_id == product_id)
    return [_sku(s) for s in (await session.execute(q)).scalars().all()]


# 加法（ADR-011）：前端依 resource=sku 顯示「這個 SKU 代碼已經存在」，field 指出是哪個欄位
_SKU_DUP = {"code": ErrorCode.CONFLICT, "resource": "sku", "field": "sku_code"}


async def create_sku(session: AsyncSession, payload) -> dict:
    if await session.get(Product, payload.product_id) is None:
        raise NotFoundError(f"product 不存在：{payload.product_id}")
    dup = (await session.execute(select(Sku).where(
        Sku.product_id == payload.product_id, Sku.sku_code == payload.sku_code))).scalar_one_or_none()
    if dup:
        raise ConflictError(f"此產品下 sku_code 已存在：{payload.sku_code}", detail=_SKU_DUP)
    s = Sku(id=uuid.uuid4(), product_id=payload.product_id, sku_code=payload.sku_code,
            name_zh=payload.name_zh, name_en=payload.name_en)
    try:
        # 兩人同時建同一個 SKU：先查後寫擋不住，靠唯一約束；輸的一方回 409 而不是 500
        async with session.begin_nested():
            session.add(s)
            await session.flush()
    except IntegrityError:
        raise ConflictError(f"此產品下 sku_code 已存在：{payload.sku_code}", detail=_SKU_DUP) from None
    return _sku(s)


async def update_sku(session: AsyncSession, sku_id: uuid.UUID, patch) -> dict:
    s = await session.get(Sku, sku_id)
    if s is None:
        raise NotFoundError(f"sku 不存在：{sku_id}")
    if patch.name_zh is not None:
        s.name_zh = patch.name_zh
    if patch.name_en is not None:
        s.name_en = patch.name_en
    if patch.is_active is not None:
        s.is_active = patch.is_active
    await session.flush()
    return _sku(s)


async def list_worksheets_by_sku(session: AsyncSession, sku_id: uuid.UUID, *, viewer: CurrentUser) -> list[dict]:
    if await session.get(Sku, sku_id) is None:
        raise NotFoundError(f"sku 不存在：{sku_id}")
    # ADR-047 5b：只列看得到的（草稿＝自己的；approver／admin 全部；已核准／已退役人人可見）
    q = select(ProcessVersion).where(ProcessVersion.sku_id == sku_id, visibility_clause(viewer))
    pvs = (await session.execute(q.order_by(ProcessVersion.created_at))).scalars().all()
    out: list[dict] = []
    for pv in pvs:
        ws = (await session.execute(select(MostWorksheet).where(
            MostWorksheet.process_version_id == pv.id))).scalar_one_or_none()
        if ws is None:
            continue
        out.append({"worksheet_id": ws.id, "version_no": pv.version_no, "status": pv.status,
                    "analyst": ws.analyst, "model_label": ws.model_label,
                    "has_layout": ws.layout_version_id is not None,
                    "owner_employee_no": pv.owner_employee_no})  # 另存新版要不要問沿用／重來（ADR-047 D3）
    return out


async def create_worksheet(session: AsyncSession, sku_id: uuid.UUID, payload, actor: str | None) -> dict:
    if await session.get(Sku, sku_id) is None:
        raise NotFoundError(f"sku 不存在：{sku_id}")
    from ddm_v2.services.v2.process_version_service import next_version_no

    version_no = await next_version_no(session, sku_id)
    # ADR-023 §3.5：新建 worksheet 的預設規則版本＝目前 active（不再寫死 V1）。
    # 無 active 直接拋 NoActiveRuleSet（500），不得靜默寫 NULL。
    rs = await get_active_rule_set(session)
    # R2a：同一 transaction snapshot published factory default；缺則 fail closed。
    mp = await get_default_modeling_policy(session)
    lp = await get_default_level_policy(session)
    pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku_id, version_no=version_no, status="draft", created_by=actor,
                        owner_employee_no=actor)  # ADR-047 D4：建立者即擁有者
    ws = MostWorksheet(
        id=uuid.uuid4(),
        process_version_id=pv.id,
        model_label=payload.model_label,
        analyst=payload.analyst,
        default_rule_set_id=rs.id,
        modeling_policy_version_id=mp.id,
        level_policy_version_id=lp.id,
        status="draft",
        revision_no=1,
        # ADR-046（2026-12-29 追記）：新工時表一律從 explicit 開始；server_default 仍是 'level'（舊資料不動）
        precedence_mode="explicit",
    )
    session.add(pv)
    session.add(ws)
    await session.flush()
    return {
        "worksheet_id": ws.id,
        "version_no": pv.version_no,
        "status": "draft",
        "revision_no": 1,
        "modeling_policy_version_id": mp.id,
        "level_policy_version_id": lp.id,
    }
