"""已寫入工時表的列：標「此動作無距離」時清掉了哪些 A、M 距離（給人看「原本多少」，改回未標示時放回）。

不推測：清掉的當下就把值明確記在那一筆處理紀錄的 `detail.cleared_distance`（存檔、寫入工時表、另存新版）；
讀取只採最近一筆，沒有就是不知道（維持 0，由距離檢查擋下）。
"""
from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.row_record import RowEvent
from ddm_v2.services.v2.no_distance import ZERO_SLOTS, distances
from ddm_v2.services.v2.row_checks import NO_DISTANCE

KEY = "cleared_distance"
MARKED = (NO_DISTANCE, "manual")  # 這兩種狀態會說明「原本多少」，改成未標示時放回
Cleared = dict[str, list[float]]


def still_cleared(was: Mapping[str, list[float]], cycle: Mapping[str, Any]) -> Cleared:
    """`was` 裡有距離、`cycle` 現在是 0 的格位（格位不存在、M 分量數不同的不算）。"""
    return {s: was[s] for s in ZERO_SLOTS if any(was.get(s) or []) and isinstance(cycle.get(s), dict)
            and not any(now := distances(s, cycle[s])) and len(now) == len(was[s])}


async def latest_cleared(session: AsyncSession, worksheet_id: uuid.UUID, row_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Cleared]:
    """每列最近一筆明確紀錄；沒有紀錄的列不在裡面。"""
    if not row_ids:
        return {}
    found = await session.execute(
        select(RowEvent.row_id, RowEvent.detail[KEY]).distinct(RowEvent.row_id)
        .where(RowEvent.worksheet_id == worksheet_id, RowEvent.row_id.in_(row_ids), RowEvent.detail.has_key(KEY))
        .order_by(RowEvent.row_id, RowEvent.id.desc()))
    return {row_id: v for row_id, v in found.tuples()}
