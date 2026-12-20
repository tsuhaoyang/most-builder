"""區域類型、物件歸區（ADR-038 D5，W7a；ADR-041 §3.5 修訂：區域在設置版本裡，歸區按版本記）。"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_ASSIGNMENTS_PER_REQUEST = 500


class ZoneCategoryOut(BaseModel):
    id: uuid.UUID
    code: str
    name_zh: str
    name_en: str
    sort_order: int
    builtin: bool


class Point3(BaseModel):
    x: float
    y: float
    z: float


class ObjectZoneOut(BaseModel):
    vocab_item_id: uuid.UUID
    zone_id: uuid.UUID
    object_point: Point3 | None
    assigned_by: str
    assigned_at: datetime


class ObjectZoneItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vocab_item_id: uuid.UUID
    zone_id: uuid.UUID | None  # null＝取消歸區


class ObjectZonesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ObjectZoneItemIn] = Field(min_length=1, max_length=MAX_ASSIGNMENTS_PER_REQUEST)


class ObjectZoneListOut(BaseModel):
    sku_id: uuid.UUID
    # 這份工時表釘住的設置版本（SKU 還沒有設置為 null；這時不能歸區）
    layout_version_id: uuid.UUID | None
    items: list[ObjectZoneOut]


class WorksheetObjectOut(BaseModel):
    """這份 WI 用到的物件（去重）與目前的歸區（D5.2 步驟 3）。"""

    vocab_item_id: uuid.UUID
    kind: str
    name_zh: str
    name_en: str | None
    # 在哪些欄位出現（object／from／to／tool）與出現的列數
    roles: list[Literal["object", "from", "to", "tool"]]
    row_count: int
    zone_id: uuid.UUID | None


class WorksheetObjectsOut(BaseModel):
    worksheet_id: uuid.UUID
    sku_id: uuid.UUID
    layout_version_id: uuid.UUID | None
    objects: list[WorksheetObjectOut]


class DefaultFixtureIn(BaseModel):
    """工時表的預設治具（ADR-043 D2）。null＝清掉。"""

    model_config = ConfigDict(extra="forbid")
    zone_id: uuid.UUID | None


class DefaultFixtureOut(BaseModel):
    worksheet_id: uuid.UUID
    default_fixture_zone_id: uuid.UUID | None
