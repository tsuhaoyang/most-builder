"""同 SKU 新版本：沿用上一版、只處理新的（ADR-043 D5）。

- **沿用**：物件（或它被合併到的保留者）用在這個 SKU **已凍結（已核准、已退役）** 的其他版本工時表的列上。
  草稿版本不算（另存新檔、並行的草稿、別人還沒核准的候選都不會讓這版的新物件變成「沿用」）。
- **相似提示**：這版新出現的物件與上一版用過的物件，正規化後一方以完整詞包含另一方，且較短者夠長：
  英文以單字邊界、較短者至少 3 個英數字（例 `K2X card`／`K2X` 會提示，`M3` 不會）；中文較短者至少 2 個字（「手」不會）。
  只比人確認過的名稱（`vocab_candidate_service.identities`：不含未覆核的機器譯名）。只提示，不自動合併。
- **不是同一個**：使用者按「不是」的一對記在 `skus.attributes.not_same_objects`（[[id, id], …]，同 SKU 不再提示）。
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.org import Sku
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
from ddm_v2.services.v2 import vocab_candidate_service as cand
from ddm_v2.services.v2 import vocab_kinds as vk

NOT_SAME_KEY = "not_same_objects"
MAX_NOT_SAME = 2000
MAX_SIMILAR = 3
_ALNUM = re.compile(r"[a-z0-9]")
_LATIN = re.compile(r"[a-z]")
_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def similar_names(a: str, b: str) -> bool:
    """兩個已正規化的名稱是否相似（一方以完整詞包含另一方）。相同不算（那是同一個，比對時就對上了）。"""
    if not a or not b or a == b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if short not in long_:
        return False
    if _LATIN.search(short):
        if len(_ALNUM.findall(short)) < 3:
            return False
        return re.search(rf"(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])", long_) is not None
    return len(_HAN.findall(short)) >= 2


async def previous_vocab_ids(session: AsyncSession, worksheet_id: uuid.UUID, sku_id: uuid.UUID) -> set[uuid.UUID]:
    """這個 SKU 已凍結的其他版本工時表的列用到的詞彙（被合併掉的換成保留者）。"""
    others = select(MostWorksheet.id).join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id).where(
        ProcessVersion.sku_id == sku_id, ProcessVersion.status != "draft", MostWorksheet.id != worksheet_id)
    ids: set[uuid.UUID] = set()
    for f in vk.ROW_FIELDS:
        col = getattr(WiRow, f)
        ids.update((await session.execute(
            select(col).distinct().where(WiRow.worksheet_id.in_(others), col.is_not(None)))).scalars())
    merged = await cand.merged_targets(session, ids)
    return {merged.get(i, i) for i in ids}


def _pair(a: uuid.UUID, b: uuid.UUID) -> list[str]:
    return sorted([str(a), str(b)])


def not_same_pairs(sku: Sku | None) -> set[tuple[str, str]]:
    raw = ((sku.attributes or {}) if sku else {}).get(NOT_SAME_KEY) or []
    return {(p[0], p[1]) for p in raw if isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)}


async def annotate(session: AsyncSession, worksheet_id: uuid.UUID, sku_id: uuid.UUID,
                   objects: list[dict[str, Any]]) -> None:
    """就地在 `draft_objects` 的每個物件加上 `carried` 與 `similar`（只對新出現的）。"""
    prev = await previous_vocab_ids(session, worksheet_id, sku_id)
    for o in objects:
        o["carried"] = o["vocab_item_id"] in prev
        o["similar"] = []
    new = [o for o in objects if not o["carried"]]
    if not new or not prev:
        return
    items = {v.id: v for v in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(list(prev | {o["vocab_item_id"] for o in new})),
                                    WorkVocabItem.deleted_at.is_(None))
    )).scalars()}
    names = await cand.identities(session, list(items.values()))
    dismissed = await _canonical_pairs(session, not_same_pairs(await session.get(Sku, sku_id)))
    olds = sorted((items[i] for i in prev if i in items and items[i].kind != vk.HAND), key=lambda v: v.name_zh.lower())
    for o in new:
        me = items.get(o["vocab_item_id"])
        if me is None or me.kind == vk.HAND:
            continue
        mine = names.get(me.id, set())
        hits: list[tuple[int, WorkVocabItem]] = []
        for old in olds:
            if old.id == me.id or tuple(_pair(me.id, old.id)) in dismissed:
                continue
            gaps = [abs(len(a) - len(b)) for a in mine for b in names.get(old.id, set()) if similar_names(a, b)]
            if gaps:
                hits.append((min(gaps), old))
        used = await cand.draft_field_usage(session, sku_id, me.id) if me.status == "candidate" and hits else set()
        for _gap, old in sorted(hits, key=lambda h: (h[0], h[1].name_zh.lower()))[:MAX_SIMILAR]:
            # 「是」只在能合併時給：新的是候選、上一版的是啟用的正式詞彙、類別相容（同 D1–D3 合併規則）
            ok = (me.status == "candidate" and old.status == "active" and old.is_active
                  and vk.group_of(me.kind) == vk.group_of(old.kind) and not vk.tool_flip(me.kind, old.kind)
                  and all(vk.allowed(f, old.kind) for f in used))
            o["similar"].append({"vocab_item_id": old.id, "name_zh": old.name_zh, "name_en": old.name_en,
                                 "kind": old.kind, "candidate": old.status == "candidate", "mergeable": ok})


async def _canonical_pairs(session: AsyncSession, pairs: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """記下的一對若有一方之後被合併掉，換成保留者再比。"""
    if not pairs:
        return pairs
    ids = {uuid.UUID(x) for p in pairs for x in p}
    merged = await cand.merged_targets(session, ids)
    out = set(pairs)
    for a, b in pairs:
        ca, cb = merged.get(uuid.UUID(a), uuid.UUID(a)), merged.get(uuid.UUID(b), uuid.UUID(b))
        if ca != cb:
            out.add(tuple(_pair(ca, cb)))
    return out


async def mark_not_same(session: AsyncSession, sku_id: uuid.UUID, a: uuid.UUID, b: uuid.UUID) -> None:
    """記下「這兩個不是同一個」（同 SKU 不再提示）。先鎖 SKU，避免兩個請求互相蓋掉。"""
    sku = (await session.execute(select(Sku).where(Sku.id == sku_id).with_for_update())).scalar_one()
    attrs = dict(sku.attributes or {})
    pairs = [p for p in (attrs.get(NOT_SAME_KEY) or []) if isinstance(p, list)]
    pair = _pair(a, b)
    if pair not in pairs:
        pairs.append(pair)
    if len(pairs) > MAX_NOT_SAME:  # 上限：丟最舊的（那一對之後可能再被提示）
        import logging

        logging.getLogger(__name__).warning("not_same_objects over %d for sku %s; dropping oldest", MAX_NOT_SAME, sku_id)
    attrs[NOT_SAME_KEY] = pairs[-MAX_NOT_SAME:]
    sku.attributes = attrs
    await session.flush()
