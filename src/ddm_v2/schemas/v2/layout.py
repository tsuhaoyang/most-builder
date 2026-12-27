"""工作站設置的版本、DSX session、擷取（ADR-041 §3.5 修訂；ADR-047 以工時表版本為範圍）。"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ddm_v2.schemas.v2.zone import Point3

# 與 dsx_client.SESSION_ID_PATTERN 同一條規則（第一個字元必須是英數，擋 `.`／`..`）
SESSION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,199}$"


class OperatorOut(BaseModel):
    code: str
    x: float
    y: float
    z: float


class DsxObjectRefOut(BaseModel):
    code: str
    label_zh: str


class LayoutZoneOut(BaseModel):
    id: uuid.UUID
    layout_version_id: uuid.UUID
    category_id: uuid.UUID
    # DSX 顯示名稱
    name: str
    dsx_zone_code: str
    # 站內局部座標（公分，原點＝作業員站位）
    center: Point3
    # DSX 列出的、放在這個區域的物件（盡力而為；沒 3D 模型的物件不會出現）
    dsx_objects: list[DsxObjectRefOut]


class LayoutVersionOut(BaseModel):
    """一個版本（不含 scene：scene 只在伺服器端用來請 DSX 還原）。"""

    id: uuid.UUID
    sku_id: uuid.UUID
    # ADR-047：屬於哪個工時表版本；null＝孤兒或尚未回填
    process_version_id: uuid.UUID | None = None
    version_no: int
    # 以哪一版為底；null＝以 DSX 原始工作站為底
    base_version_id: uuid.UUID | None
    # 作業員身體中心；DSX 沒給為 null，算距離時改用建模政策的人端偏移
    operator: OperatorOut | None
    zone_count: int
    scene_bytes: int
    created_by: str
    created_at: datetime


class LayoutVersionListOut(BaseModel):
    sku_id: uuid.UUID
    versions: list[LayoutVersionOut]


class LayoutDetailOut(BaseModel):
    version: LayoutVersionOut
    zones: list[LayoutZoneOut]


class LayoutSessionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["edit", "view"]
    # edit：以哪一版為底（不給＝工時表自己釘的版本；沒釘＝DSX 原始工作站）。view：必填
    layout_version_id: uuid.UUID | None = None


class LayoutSessionOut(BaseModel):
    session_id: str
    # 前端放進 iframe 的網址（已確認和 DSX 同源）
    embed_url: str
    mode: Literal["edit", "view"]
    base_version_id: uuid.UUID | None


class CaptureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 這個 session 屬於哪個工時表版本、以哪一版為底，都以 MOST 開 session 時記的為準（不收前端帶的）
    session_id: str = Field(pattern=SESSION_ID_PATTERN)


class CaptureOut(BaseModel):
    detail: LayoutDetailOut
    # 內容和最新版完全相同，沒有建新版
    unchanged: bool
    # 內容沒變（unchanged）但工時表改釘到了這一版（前端提示「內容沒變，已改用這一版」）
    repinned: bool = False
    # 這次調整所用的底版本是不是這份工時表自己的最新版（false＝底不是最新，或別人在這之間存了新版）
    based_on_latest: bool
    # 物件歸區從上一版帶過來幾筆；區域已不存在而沒帶的幾筆
    carried_assignments: int
    dropped_assignments: int


class WorksheetLayoutOut(BaseModel):
    """這份工時表釘住的設置版本。這份工時表還沒釘設置時 layout 為 null。"""

    worksheet_id: uuid.UUID
    sku_id: uuid.UUID
    layout: LayoutDetailOut | None
    latest_version_id: uuid.UUID | None
    is_latest: bool


class RepinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layout_version_id: uuid.UUID


class RepinOut(BaseModel):
    layout: WorksheetLayoutOut
    unchanged: bool
    carried_assignments: int
    dropped_assignments: int
