"""SKU 工作站設置的版本（ADR-041 §3.5 修訂；migration v2_0060）。

一個版本＝DSX 在某個時間點回報的整份設置：區域（`sku_zones`，屬於版本）、作業員身體中心、DSX 自己的完整場景 `scene`。
MOST 是版本的正本；`scene` 原樣保存、原樣送回 DSX 還原，MOST 不解讀。**版本存了就不可修改**（DB trigger 擋 UPDATE，
DELETE 只放行 SKU 刪除的 CASCADE）。設置按 SKU（不同廠區的同一個 SKU 編號是不同的 SKU）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from ddm_v2.models.v2.base import Base, uuid_pk

# scene 單份上限（序列化後位元組；與 DSX 契約 §4 一致）
MAX_SCENE_BYTES = 1024 * 1024


class SkuLayoutVersion(Base):
    __tablename__ = "sku_layout_versions"

    id: Mapped[UUID] = uuid_pk()
    sku_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False)
    # ADR-047 D1（v2_0066）：這個設置版本屬於哪個工時表版本；NULL＝孤兒（沒有任何工時表用）或尚未回填。
    # 複合 FK 保證與 sku_id 一致。唯一允許的 UPDATE：NULL→值一次（trigger 把關）
    process_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    # 每個 SKU 從 1 遞增，由 MOST 發（DSX 自己的 revision 不影響）
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    # 這一版是以哪一版為底調整出來的；NULL＝以 DSX 原始工作站為底。只記錄，不設 FK（版本不可刪、不可改）
    base_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    # {code, x, y, z}：作業員身體中心（公分，原點＝作業員站位）；DSX 沒給為 NULL
    operator: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # DSX 自己的完整場景資料：原樣保存、原樣送回，MOST 不解讀
    scene: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    scene_hash: Mapped[str] = mapped_column(Text, nullable=False)
    scene_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    zone_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    # 一定要用資料庫的 NOW()（交易開始時間）：sku_zones 的 INSERT trigger 靠它判斷「是不是建立這個版本的同一個交易」
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["process_version_id", "sku_id"], ["process_versions.id", "process_versions.sku_id"],
            name="fk_sku_layout_versions_process_version_same_sku", ondelete="CASCADE",
        ),
        # NULL 者維持 SKU 內唯一；有工時表版本者在該工時表版本內唯一（ADR-047 D1）
        Index("uq_sku_layout_versions_sku_version", "sku_id", "version_no", unique=True,
              postgresql_where=text("process_version_id IS NULL")),
        Index("uq_sku_layout_versions_pv_version", "process_version_id", "version_no", unique=True,
              postgresql_where=text("process_version_id IS NOT NULL")),
        UniqueConstraint("id", "sku_id", name="uq_sku_layout_versions_id_sku"),
        CheckConstraint("version_no >= 1", name="version_positive"),
        CheckConstraint(f"scene_bytes BETWEEN 0 AND {MAX_SCENE_BYTES}", name="scene_size"),
    )


class LayoutSession(Base):
    """MOST 開過的 DSX session：擷取與關閉都要對得上（DSX 的回應不帶 SKU），也用來限制每人同時開的數量。"""

    __tablename__ = "layout_sessions"

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    sku_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False)
    # ADR-047 D1（v2_0066）：新 session 之後（步驟 6）必填；舊 session 為 NULL
    process_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    # 這個 session 是以哪一版為底開的（NULL＝DSX 原始工作站）；擷取時以這裡記的為準，不信前端
    base_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["process_version_id", "sku_id"], ["process_versions.id", "process_versions.sku_id"],
            name="fk_layout_sessions_process_version_same_sku", ondelete="CASCADE",
        ),
        CheckConstraint("mode IN ('edit','view')", name="mode"),
        Index("ix_layout_sessions_user_created", "created_by", "created_at"),
    )
