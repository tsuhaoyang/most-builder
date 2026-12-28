"""目錄/結構契約：Site / Product / Sku / 建立工序表。"""
from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import BaseModel, StringConstraints

# ADR-039 U2：新增工時表時 analyst 可就地建產品與 SKU，所以名稱與代碼在 API 邊界就要擋空白與超長
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class SiteOut(BaseModel):
    id: uuid.UUID
    external_code: str | None
    name_zh: str
    name_en: str | None
    is_active: bool


class ProductIn(BaseModel):
    site_id: uuid.UUID
    name_zh: Name
    external_code: Code | None = None
    name_en: str | None = None
    description: str | None = None


class ProductPatch(BaseModel):
    name_zh: str | None = None
    name_en: str | None = None
    description: str | None = None
    is_active: bool | None = None


class ProductOut(BaseModel):
    id: uuid.UUID
    site_id: uuid.UUID
    external_code: str | None
    name_zh: str
    name_en: str | None
    description: str | None
    is_active: bool


class SkuIn(BaseModel):
    product_id: uuid.UUID
    sku_code: Code
    name_zh: Name | None = None
    name_en: str | None = None


class SkuPatch(BaseModel):
    name_zh: str | None = None
    name_en: str | None = None
    is_active: bool | None = None


class SkuOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    sku_code: str
    name_zh: str | None
    name_en: str | None
    is_active: bool


class WorksheetCreateIn(BaseModel):
    model_label: str | None = None
    analyst: str | None = None


class WorksheetSummaryOut(BaseModel):
    worksheet_id: uuid.UUID
    version_no: str
    status: str
    analyst: str | None
    model_label: str | None
    has_layout: bool = False  # 這份工時表是否已釘工作站設置
    owner_employee_no: str | None = None  # ADR-047 5b：擁有者員編（加法欄位；NULL＝舊資料待 admin 指派）


class WorksheetCreateOut(BaseModel):
    worksheet_id: uuid.UUID
    version_no: str
    status: str
    revision_no: int = 1
    modeling_policy_version_id: uuid.UUID | None = None
    level_policy_version_id: uuid.UUID | None = None
