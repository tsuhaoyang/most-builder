"""每列的處理紀錄（ADR-041 §3；migration v2_0058）。

`row_id` 是列的終身 id（草稿 id＝寫入後的工時表列 id）。刻意不對 `wi_rows`／`wi_draft_rows` 設 FK：
工時表存檔會整批刪掉再重寫 `wi_rows`，FK＋CASCADE 會把紀錄一起刪掉。只跟著工時表（CASCADE）。
寫入一律經 `services/v2/row_records.record()`（同交易 upsert stage＋append event），不在各處直接寫表。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, SmallInteger, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from ddm_v2.models.v2.base import Base

STAGES = ("input", "parse", "link", "compute", "human_edit", "confirm", "level", "approve")
EVENT_STAGES = (*STAGES, "delete")
OUTCOMES = ("done", "failed", "degraded", "skipped", "stale")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN (" + ",".join(f"'{v}'" for v in values) + ")"


class RowStage(Base):
    __tablename__ = "row_stages"

    row_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    stage: Mapped[str] = mapped_column(Text, primary_key=True)
    worksheet_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("most_worksheets.id", ondelete="CASCADE"), nullable=False
    )
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    fingerprint: Mapped[str | None] = mapped_column(Text)
    ref_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    detail_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"))

    __table_args__ = (
        CheckConstraint(_in("stage", STAGES), name="stage"),
        CheckConstraint(_in("outcome", OUTCOMES), name="outcome"),
        CheckConstraint("octet_length(detail::text) <= 8192", name="detail_size"),
        Index("ix_row_stages_ws_stage_outcome", "worksheet_id", "stage", "outcome"),
    )


class RowEvent(Base):
    __tablename__ = "row_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    row_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    worksheet_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("most_worksheets.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    changes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    detail_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"))

    __table_args__ = (
        CheckConstraint(_in("stage", EVENT_STAGES), name="stage"),
        CheckConstraint(_in("outcome", OUTCOMES), name="outcome"),
        CheckConstraint("octet_length(coalesce(changes::text, '')) + octet_length(detail::text) <= 16384", name="size"),
        Index("ix_row_events_row", "row_id", "occurred_at"),
        Index("ix_row_events_ws", "worksheet_id", "occurred_at"),
    )
