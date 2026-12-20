"""區域類型、設置版本裡的區域、物件歸區（ADR-038 D5；ADR-041 §3.5 修訂／migration v2_0060）。

一個 SKU 一個標準工作站（D5.1）；工作站的設置是**版本**（`layout.SkuLayoutVersion`，不可變）。區域屬於版本，
編號是 DSX 的區域編號，類型固定（新擷取四種 `ZONE_TYPES`；既有版本另可有舊的組裝區，`ZONE_TYPES_READ`），不提供手動新增。座標是站內局部座標（公分，原點＝作業員站位），
只來自 DSX 回報、使用者按「擷取目前設置」存成的版本（I6）。物件歸區按版本記，可編輯。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from ddm_v2.models.v2.base import Base, uuid_pk

# ADR-043 D3：DSX 回的 type 只收四種（拿料、工具、治具、垃圾）；組裝在產品上、產品在治具上，不需要組裝區。
# 既有設置版本不可變，舊的 `assembly` 區域保留可讀（CHECK 仍允許，只為既有版本）。
ZONE_TYPES = ("pick", "tool", "trash", "fixture")
ZONE_TYPES_READ = ("pick", "assembly", "tool", "trash", "fixture")


def _now_col() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class ZoneCategory(Base):
    __tablename__ = "zone_categories"

    id: Mapped[UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name_zh: Mapped[str] = mapped_column(Text, nullable=False)
    name_en: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("100"))
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _now_col()

    __table_args__ = (
        UniqueConstraint("code", name="uq_zone_categories_code"),
        CheckConstraint("code ~ '^[a-z][a-z0-9_]{0,39}$'", name="code_format"),
        CheckConstraint("code IN ('pick','assembly','tool','trash','fixture')", name="fixed_codes"),
    )


class SkuZone(Base):
    """某個設置版本裡的一個區域（不可變：DB trigger 擋 UPDATE、直接 DELETE）。"""

    __tablename__ = "sku_zones"

    id: Mapped[UUID] = uuid_pk()
    layout_version_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("sku_layout_versions.id", ondelete="CASCADE"), nullable=False
    )
    category_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("zone_categories.id", ondelete="RESTRICT"), nullable=False
    )
    # DSX 顯示名稱
    name: Mapped[str] = mapped_column(Text, nullable=False)
    dsx_zone_code: Mapped[str] = mapped_column(Text, nullable=False)
    center_x: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    center_y: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    center_z: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    # DSX 列出的、放在這個區域的物件 [{code, label_zh}]；盡力而為（沒 3D 模型的物件不會出現），只用於建議歸區
    dsx_objects: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    __table_args__ = (
        UniqueConstraint("layout_version_id", "dsx_zone_code", name="uq_sku_zones_version_code"),
        UniqueConstraint("id", "layout_version_id", name="uq_sku_zones_id_version"),
    )


class SkuObjectZone(Base):
    """物件歸到哪個區域，按設置版本記（可編輯：這是 MOST 使用者資料，不是 DSX 的歷史定義）。"""

    __tablename__ = "sku_object_zones"

    layout_version_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("sku_layout_versions.id", ondelete="CASCADE"), primary_key=True
    )
    vocab_item_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("work_vocab_items.id", ondelete="CASCADE"), primary_key=True
    )
    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    # D5.5 預留：物件自己的座標（有就優先用，否則用所屬區域中心）
    object_x: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    object_y: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    object_z: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    assigned_by: Mapped[str] = mapped_column(Text, nullable=False)
    assigned_at: Mapped[datetime] = _now_col()

    __table_args__ = (
        # 區域必須是同一個版本的（NO ACTION：版本被刪時區域與歸區在同一個 statement 一起 CASCADE）
        ForeignKeyConstraint(
            ["zone_id", "layout_version_id"], ["sku_zones.id", "sku_zones.layout_version_id"],
            name="fk_sku_object_zones_zone_same_version",
        ),
        CheckConstraint(
            "(object_x IS NULL) = (object_y IS NULL) AND (object_y IS NULL) = (object_z IS NULL)",
            name="object_complete",
        ),
        Index("ix_sku_object_zones_zone", "zone_id"),
    )
