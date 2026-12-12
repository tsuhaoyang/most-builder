"""區域、DSX 同步、物件歸區（ADR-038 D5，W7a；ADR-041 §3.5：區域只由 DSX 同步建立）。"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_ZONES_PER_SKU = 200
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


class ZoneOut(BaseModel):
    id: uuid.UUID
    sku_id: uuid.UUID
    category_id: uuid.UUID
    # DSX 顯示名稱
    name: str
    dsx_zone_code: str
    # 最近一次同步 DSX 已無這個區域（還有物件歸在底下所以留著；要重新歸區）
    dsx_missing: bool
    # 站內局部座標（公分，原點＝作業員站位）；DSX 已無時為 null
    center: Point3 | None
    center_snapshot_id: uuid.UUID | None
    updated_at: datetime


class ZoneListOut(BaseModel):
    sku_id: uuid.UUID
    zones: list[ZoneOut]
    # 最近一次同步（沒同步過為 null）
    last_snapshot: SnapshotOut | None = None


class SnapshotOut(BaseModel):
    id: uuid.UUID
    sku_id: uuid.UUID
    dsx_station_id: str
    placement_revision: int
    synced_by: str
    synced_at: datetime
    placement_count: int
    # 作業員身體中心（DSX 編號與座標）；DSX 沒給為 null，算距離時改用建模政策的人端偏移
    operator: OperatorOut | None = None


class OperatorOut(BaseModel):
    code: str
    x: float
    y: float
    z: float


class SyncOut(BaseModel):
    snapshot: SnapshotOut
    # 前一份快照（第一次同步為 null）：DSX 站別或版本和上次不同時，畫面要提示（D5.4：同步進哪個 SKU 靠使用者）
    previous_snapshot: SnapshotOut | None = None
    zones: list[ZoneOut]
    # 這次同步新建的區域
    added_zone_ids: list[uuid.UUID]
    # DSX 已無、但還有物件歸在底下而留著的區域（中心座標已清空）
    missing_zone_ids: list[uuid.UUID]
    # DSX 已無、沒有物件而刪掉的區域數
    removed_count: int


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
    objects: list[WorksheetObjectOut]


ZoneListOut.model_rebuild()
SnapshotOut.model_rebuild()
