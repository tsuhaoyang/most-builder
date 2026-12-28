"""候選物件（ADR-040 D2，V2）。

解析或手填出現的物件文字（目標物、從哪裡、到哪裡、元件、工具）：

1. 先對**正式主數據**（`status='active'`）比對名稱或同義詞相同者（正規化後比：去頭尾空白、
   全形轉半形、英文不分大小寫、內部空白合併），對得到就用它。**不分類別比**（ADR-043 D5）：同一個東西不論當目標物
   還是到哪裡都是同一個物件；比到的類別不是這一格可選的（`vocab_kinds.FIELD_KINDS`，例：目標物格比到地點）就不連、
   不另建同名物件（`resolve_for_field` 回報不符）。同義詞存在 `attributes.aliases`（字串陣列）；
   IE 把候選合併到正式詞彙時，候選的名稱會記成該詞彙的同義詞，下次直接對上。
2. 再找這個 SKU 已有的候選（同名，不分類別），有就共用。
3. 都沒有才建一筆候選：只屬於這個 SKU，`candidate_source` 記怎麼來的（AI 明寫／規則解析／手填／匯入；`ai_inferred`＝AI 推定，ADR-043 D4 起不再產生，只留在舊資料）。

核准工時表時（`promote_for_worksheet`），把這一版用到的候選升格成正式主數據：
- 升格前再比一次：其間有人建了同名正式詞彙 → 改指到正式詞彙（同 SKU 其他還指著這個候選的列也一起改），候選刪除；
- 否則候選直接轉正式（`status='active'`，清掉 SKU 範圍，保留 `candidate_source` 並記升格時間與人）。

名稱的補齊（翻譯）由 `vocab_translation_service` 做（V5，標「機器翻譯、待覆核」）；這裡只處理比對與建立，`name_en` 保留呼叫端給的值。
名稱本身是英文時（Howard 2026-12-17，ADR-040 D4 追記二），翻譯會把原文移到 `name_en`、機器中文寫進 `name_zh`
（`attributes.name_zh_machine`），並永久記 `attributes.name_origin_lang='en'`。
- 辨識（文字對正式詞彙、候選對候選、升格對正式詞彙）用 `identity_names`：`names_of` 但不含還沒人看過的機器譯名
  （機器中文看 `attributes.name_zh_machine`，機器英文看英文覆核狀態 `machine`；ADR-043 D5）——機器譯名碰巧等於
  另一個詞彙的名稱時不能被當成同一個東西。合併時機器譯名（英文或中文）不記成同義詞（`merge_into`）。
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion, WiRow
from ddm_v2.schemas.v2.worksheet import WiRowSaveIn
from ddm_v2.services.v2 import vocab_kinds as vk

KINDS = vk.KINDS  # 可以有候選的類別（ADR-043 D1：零件、工具、地點、手）
SOURCES = ("ai", "ai_inferred", "rule", "manual", "import")
MAX_NAME = 200

# 列上的詞彙欄 → 建新物件時的預設類別（每格可選的類別見 vocab_kinds.FIELD_KINDS）
ROW_FIELDS: dict[str, str] = {f: kinds[0] for f, kinds in vk.FIELD_KINDS.items()}


_group = vk.group_of  # 同名就是同一個東西的類別：零件、地點、工具一組；手自己一組

_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    """比對用的正規化：同 `clean_name`（NFKC、去格式／控制字元、合併空白、去頭尾），再轉小寫；不限長。"""
    s = unicodedata.normalize("NFKC", text or "")
    s = "".join(" " if unicodedata.category(c) == "Cc" else c for c in s
                if unicodedata.category(c) not in {"Cf", "Cs", "Zl", "Zp"})
    return _SPACES.sub(" ", s).strip().lower()


def clean_name(text: str) -> str:
    """要存下來的名稱：NFKC、去掉格式／控制字元（零寬、bidi、C0／C1）、合併空白、去頭尾，限長。保留大小寫。"""
    s = unicodedata.normalize("NFKC", text or "")
    s = "".join(" " if unicodedata.category(c) == "Cc" else c for c in s
                if unicodedata.category(c) not in {"Cf", "Cs", "Zl", "Zp"})
    return _SPACES.sub(" ", s).strip()[:MAX_NAME]


# 「中文名是機器從英文翻的、待覆核」與「名稱原本是英文」記在 attributes（不新增欄位）
ZH_MACHINE_KEY = "name_zh_machine"
ORIGIN_KEY = "name_origin_lang"


def zh_is_machine(v: WorkVocabItem) -> bool:
    """中文名是機器從英文翻的、還沒有人改過或確認（值是物件：from_en、by、note）。"""
    return bool((v.attributes or {}).get(ZH_MACHINE_KEY))


def origin_is_en(v: WorkVocabItem) -> bool:
    """名稱原本是英文（英文名是原文、不是譯文）。確認中文後仍保留。"""
    return (v.attributes or {}).get(ORIGIN_KEY) == "en"


def identity_names(v: WorkVocabItem, *, en_is_machine: bool = False) -> set[str]:
    """辨識同一個詞彙用的名稱：`names_of`，但不含還沒人看過的機器譯名（中文看 attributes；英文由呼叫端查覆核狀態）。"""
    out = names_of(v)
    if zh_is_machine(v):
        out.discard(normalize(v.name_zh))
    if en_is_machine and v.name_en:
        out.discard(normalize(v.name_en))
        # 同義詞裡若有同字也是人記的，加回去
        aliases = (v.attributes or {}).get("aliases") or []
        out |= {normalize(a) for a in aliases if isinstance(a, str) and normalize(a) == normalize(v.name_en)}
    return out


async def machine_en_ids(session: AsyncSession, items: list[WorkVocabItem]) -> set[uuid.UUID]:
    """英文名是機器翻譯、還沒人覆核的詞彙（`name_en_state == 'machine'`）。"""
    from ddm_v2.services.v2.vocab_translation_service import states_for

    with_en = [v for v in items if v.name_en]
    return {vid for vid, st in (await states_for(session, with_en)).items() if st == "machine"} if with_en else set()


async def identities(session: AsyncSession, items: list[WorkVocabItem]) -> dict[uuid.UUID, set[str]]:
    machine = await machine_en_ids(session, items)
    return {v.id: identity_names(v, en_is_machine=v.id in machine) for v in items}


async def sku_of_worksheet(session: AsyncSession, worksheet_id: uuid.UUID) -> uuid.UUID | None:
    return (await session.execute(
        select(ProcessVersion.sku_id).join(MostWorksheet, MostWorksheet.process_version_id == ProcessVersion.id)
        .where(MostWorksheet.id == worksheet_id)
    )).scalar_one_or_none()


async def _active_match(session: AsyncSession, kinds: tuple[str, ...], key: str,
                        prefer: tuple[str, ...] = ()) -> WorkVocabItem | None:
    """這幾類的正式詞彙中，名稱或同義詞正規化後相同者（不含未覆核的機器譯名；ADR-043 D5）：先取 `prefer` 類別的，
    再依建立時間。詞彙量小，直接在 Python 端比。"""
    rows = list((await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.kind.in_(kinds), WorkVocabItem.status == "active",
                                    WorkVocabItem.deleted_at.is_(None), WorkVocabItem.is_active.is_(True))
        .order_by(WorkVocabItem.created_at, WorkVocabItem.id)
    )).scalars())
    near = [r for r in rows if key in names_of(r)]
    if not near:
        return None
    ids = await identities(session, near)
    hits = [r for r in near if key in ids[r.id]]
    if not hits:
        return None
    return next((r for r in hits if r.kind in prefer), hits[0])


def names_of(v: WorkVocabItem) -> set[str]:
    """詞彙的所有比對名稱（中文、英文、同義詞），正規化後。"""
    out = {normalize(v.name_zh)}
    if v.name_en:
        out.add(normalize(v.name_en))
    aliases = (v.attributes or {}).get("aliases") or []
    if isinstance(aliases, list):
        out |= {normalize(a) for a in aliases if isinstance(a, str) and a.strip()}
    out.discard("")
    return out


def _edit_distance_le1(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = j = diff = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        diff += 1
        if diff > 1:
            return False
        if len(a) == len(b):
            i += 1
        j += 1
    return diff + (len(b) - j) + (len(a) - i) <= 1


def is_similar(a: str, b: str) -> bool:
    """名稱相近（提示合併用，不自動合併）：一方包含另一方（短的至少 2 字），或只差一個字（長的至少 3 字）。"""
    if not a or not b or a == b:
        return False
    if min(len(a), len(b)) >= 2 and (a in b or b in a):
        return True
    return min(len(a), len(b)) >= 2 and max(len(a), len(b)) >= 3 and _edit_distance_le1(a, b)


async def similar_active(session: AsyncSession, cand: WorkVocabItem, limit: int = 3) -> list[WorkVocabItem]:
    key = normalize(cand.name_zh)
    out: list[WorkVocabItem] = []
    for r in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.kind.in_(_group(cand.kind)), WorkVocabItem.status == "active",
                                    WorkVocabItem.deleted_at.is_(None), WorkVocabItem.is_active.is_(True))
        .order_by(WorkVocabItem.name_zh)
    )).scalars():
        if any(is_similar(key, n) for n in names_of(r)):
            out.append(r)
            if len(out) >= limit:
                break
    return out


async def list_for_worksheet(
    session: AsyncSession, worksheet_id: uuid.UUID, *, include_drafts: bool = True,
) -> list[tuple[WorkVocabItem, int, int]]:
    """這份工時表用到的候選物件：(候選, 工時表列數, 未寫入草稿列數)。

    核准只升格**工時表列**用到的候選；只在草稿裡的候選要等寫入工時表後才會升格，畫面分開顯示。
    """
    counts: dict[uuid.UUID, int] = {}
    dcounts: dict[uuid.UUID, int] = {}
    for r in (await session.execute(select(WiRow).where(WiRow.worksheet_id == worksheet_id))).scalars():
        for f in ROW_FIELDS:
            v = getattr(r, f)
            if v is not None:
                counts[v] = counts.get(v, 0) + 1
    for d in (await session.execute(
        select(WiDraftRow).where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status != "committed")
    )).scalars() if include_drafts else ():  # 草稿是個人暫存：無權者不算草稿裡的候選（S1）
        for f in ROW_FIELDS:
            raw = (d.content or {}).get(f)
            try:
                v = uuid.UUID(str(raw)) if raw else None
            except ValueError:
                v = None
            if v is not None:
                dcounts[v] = dcounts.get(v, 0) + 1
    ids = set(counts) | set(dcounts)
    if not ids:
        return []
    cands = (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(ids), WorkVocabItem.status == "candidate",
                                    WorkVocabItem.deleted_at.is_(None))
        .order_by(WorkVocabItem.kind, WorkVocabItem.name_zh)
    )).scalars().all()
    return [(c, counts.get(c.id, 0), dcounts.get(c.id, 0)) for c in cands]


async def draft_worksheet_ids(session: AsyncSession, sku_id: uuid.UUID | None) -> list[uuid.UUID]:
    """這個 SKU 還在草稿狀態的工時表（依 id 排序，鎖的順序固定）。"""
    if sku_id is None:
        return []
    return list((await session.execute(
        select(MostWorksheet.id).join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
        .where(ProcessVersion.sku_id == sku_id, ProcessVersion.status == "draft").order_by(MostWorksheet.id)
    )).scalars().all())


async def lock_draft_worksheets(session: AsyncSession, sku_id: uuid.UUID | None) -> list[uuid.UUID]:
    """合併前先鎖這個 SKU 的草稿工時表（與核准、存檔同一把鎖、同一順序：先工時表、後詞彙）。"""
    ids = await draft_worksheet_ids(session, sku_id)
    if ids:
        await session.execute(
            select(MostWorksheet.id).where(MostWorksheet.id.in_(ids)).order_by(MostWorksheet.id).with_for_update()
        )
    return ids


MAX_ALIASES = 50
MAX_MERGE_DEPTH = 20  # 合併鏈：每次改類別另建會多一層（part→tool→part…），留足空間


async def merge_into(session: AsyncSession, cand: WorkVocabItem, target: WorkVocabItem) -> dict[str, int]:
    """候選併入正式詞彙。回傳 {rows, worksheets}（改指的列數與工時表數）。

    - 只改這個 SKU **草稿**工時表的列與草稿；已核准／退役的版本不動（它們不會指到候選：核准時已升格）。
    - 物件歸區（`sku_object_zones`）跟著改指：目標在這個 SKU 還沒歸區 → 候選的歸區轉給目標；
      目標已有歸區 → 保留目標的，刪掉候選的。
    - 候選的中文（與英文）名稱記成正式詞彙的同義詞（`attributes.aliases`，上限 50）；機器譯名（未覆核的英文、
      未確認的中文）不記。
    - 被改的草稿工時表重算 content_hash（內容雜湊含詞彙 id）；revision 不動，畫面拿舊 id 存檔由 `remap_row_vocab` 兜底。
    """
    from ddm_v2.models.v2.zone import SkuObjectZone
    from ddm_v2.services.v2.worksheet_revision import content_hash_from_read, set_content_hash

    ws_ids = await draft_worksheet_ids(session, cand.candidate_sku_id)
    touched: set[uuid.UUID] = set()
    n_rows = 0
    zones_dropped = 0
    for field in ROW_FIELDS:
        col = getattr(WiRow, field)
        res = await session.execute(
            update(WiRow).where(col == cand.id, WiRow.worksheet_id.in_(ws_ids)).values({field: target.id})
            .returning(WiRow.worksheet_id)
        )
        hit = res.scalars().all()
        n_rows += len(hit)
        touched |= set(hit)
    await _repoint_drafts(session, ws_ids, cand.id, target.id)
    if cand.candidate_sku_id is not None:
        # 歸區按設置版本記：這個 SKU 每一版裡候選的歸區都轉給目標（目標在該版已有歸區就保留目標的）
        from ddm_v2.models.v2.layout import SkuLayoutVersion

        sku_versions = select(SkuLayoutVersion.id).where(SkuLayoutVersion.sku_id == cand.candidate_sku_id)
        from ddm_v2.models.v2.zone import SkuZone, ZoneCategory

        for oz, zone_type in (await session.execute(
            select(SkuObjectZone, ZoneCategory.code).join(SkuZone, SkuZone.id == SkuObjectZone.zone_id)
            .join(ZoneCategory, ZoneCategory.id == SkuZone.category_id)
            .where(SkuObjectZone.vocab_item_id == cand.id, SkuObjectZone.layout_version_id.in_(sku_versions))
        )).all():
            mine = await session.get(SkuObjectZone, (oz.layout_version_id, target.id))
            if mine is None and not vk.zone_allowed(target.kind, zone_type):
                zones_dropped += 1  # 目標的類別不能歸到這種區域（例：地點歸在治具區、併進零件）：不帶過去
            elif mine is None:
                session.add(SkuObjectZone(layout_version_id=oz.layout_version_id, vocab_item_id=target.id,
                                          zone_id=oz.zone_id, object_x=oz.object_x, object_y=oz.object_y,
                                          object_z=oz.object_z, assigned_by=oz.assigned_by))
            await session.delete(oz)
    names = names_of(target)
    # 候選的英文名若是機器翻譯、尚未覆核，不記成正式詞彙的同義詞（同義詞會參與比對，也會被帶進術語表）
    from ddm_v2.services.v2 import i18n_service

    st = await i18n_service.get_review_state(session, "vocab_item", str(cand.id), "name")
    en_alias = "" if (st is not None and st.source in ("machine", "legacy_seed", "untranslated")) else (cand.name_en or "")
    # 候選的中文名若是機器從英文翻的、尚未確認，同理不記
    zh_alias = "" if zh_is_machine(cand) else cand.name_zh
    new_aliases = [n for n in (clean_name(zh_alias), clean_name(en_alias)) if n]
    attrs = dict(target.attributes or {})
    aliases = [a for a in (attrs.get("aliases") or []) if isinstance(a, str)]
    for n in new_aliases:
        if normalize(n) not in names and len(aliases) < MAX_ALIASES:
            aliases.append(n)
            names.add(normalize(n))
    if aliases != list(attrs.get("aliases") or []):
        attrs["aliases"] = aliases
        target.attributes = attrs
    # 軟刪並記下併到哪裡：畫面還拿著舊 id 存檔時，`remap_row_vocab` 會改指過去（合併不動工時表 revision）
    cand.deleted_at = datetime.now(timezone.utc)
    cand.is_active = False
    cand.attributes = {**(cand.attributes or {}), "merged_into": str(target.id)}
    await session.flush()
    for wid in sorted(touched):
        from ddm_v2.services.v2.worksheet_service import read_worksheet

        await set_content_hash(session, worksheet_id=wid,
                               content_hash=content_hash_from_read(await read_worksheet(session, wid)))
    return {"rows": n_rows, "worksheets": len(touched), "zones_dropped": zones_dropped}


async def draft_field_usage(session: AsyncSession, sku_id: uuid.UUID | None, vocab_id: uuid.UUID) -> set[str]:
    """這個詞彙在這個 SKU 草稿工時表（列與未寫入草稿）用在哪些格。"""
    ws_ids = await draft_worksheet_ids(session, sku_id) if sku_id is not None else []
    return await field_usage(session, vocab_id, ws_ids)


async def field_usage(session: AsyncSession, vocab_id: uuid.UUID, ws_ids: list[uuid.UUID] | None) -> set[str]:
    """詞彙在哪些格被用到：`ws_ids=None` 看所有草稿版本的工時表，否則只看這幾份。"""
    if ws_ids is None:
        ws_ids = list((await session.execute(
            select(MostWorksheet.id).join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
            .where(ProcessVersion.status == "draft"))).scalars())
    if not ws_ids:
        return set()
    used: set[str] = set()
    for f in ROW_FIELDS:
        col = getattr(WiRow, f)
        if (await session.execute(select(WiRow.id).where(col == vocab_id, WiRow.worksheet_id.in_(ws_ids)).limit(1))).first():
            used.add(f)
    s_id = str(vocab_id)
    for content in (await session.execute(
        select(WiDraftRow.content).where(WiDraftRow.worksheet_id.in_(ws_ids), WiDraftRow.status != "committed")
    )).scalars():
        used |= {f for f in ROW_FIELDS if (content or {}).get(f) == s_id}
    return used


async def frozen_row_refs(session: AsyncSession, vocab_id: uuid.UUID) -> int:
    """已核准、已退役（非草稿）版本的工時表列引用這個詞彙的列數。"""
    from sqlalchemy import or_

    return (await session.execute(
        select(func.count()).select_from(WiRow)
        .join(MostWorksheet, MostWorksheet.id == WiRow.worksheet_id)
        .join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
        .where(ProcessVersion.status != "draft", or_(*(getattr(WiRow, f) == vocab_id for f in ROW_FIELDS)))
    )).scalar_one()


async def merged_targets(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """被合併掉的詞彙（已刪、記了 `merged_into`；候選合併、v2_0063、改類別另建）→ 最終的保留者。沿鏈走到底。"""
    out: dict[uuid.UUID, uuid.UUID] = {}
    todo = set(ids)
    for _ in range(MAX_MERGE_DEPTH):
        if not todo:
            break
        nxt: set[uuid.UUID] = set()
        for vid, attrs in (await session.execute(
            select(WorkVocabItem.id, WorkVocabItem.attributes)
            .where(WorkVocabItem.id.in_(list(todo)), WorkVocabItem.deleted_at.is_not(None))
        )).all():
            into = (attrs or {}).get("merged_into")
            if not into:
                continue
            try:
                out[vid] = uuid.UUID(str(into))
            except ValueError:
                continue
            nxt.add(out[vid])
        todo = nxt
    for k in list(out):
        t, seen = out[k], {k}
        while t in out and t not in seen:
            seen.add(t)
            t = out[t]
        out[k] = t
    return out


async def remap_row_vocab(session: AsyncSession, ws: MostWorksheet, rows: list[WiRowSaveIn]) -> None:
    """存檔前：被合併掉的詞彙（候選合併、或 v2_0063 併掉的正式詞彙）改指保留者；指到別的 SKU 的候選 → 422。
    就地修改 `rows`（WiRowSaveIn）。"""
    ids = {getattr(r, f) for r in rows for f in ROW_FIELDS if getattr(r, f, None) is not None}
    if not ids:
        return
    merged = await merged_targets(session, ids)
    if merged:
        kinds = dict((await session.execute(
            select(WorkVocabItem.id, WorkVocabItem.kind).where(WorkVocabItem.id.in_(set(merged.values())))
        )).all())
        for r in rows:
            for f in ROW_FIELDS:
                v = getattr(r, f, None)
                if v not in merged:
                    continue
                if not vk.allowed(f, kinds.get(merged[v], "")):
                    from ddm_v2.errors.registry import ErrorCode
                    from ddm_v2.exceptions import ValidationError

                    raise ValidationError(
                        "這個物件已合併到另一個類別的物件，這一格放不下，請重新選擇",
                        detail={"code": ErrorCode.VOCAB_KIND_FIELD_CONFLICT, "field": f, "vocab_id": str(v),
                                "into_vocab_id": str(merged[v])},
                    )
                setattr(r, f, merged[v])
        ids = {merged.get(i, i) for i in ids}
    items = {v.id: v for v in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(ids), WorkVocabItem.status == "candidate")
    )).scalars()}
    if not items:
        return
    sku_id = (await session.execute(
        select(ProcessVersion.sku_id).where(ProcessVersion.id == ws.process_version_id)
    )).scalar_one()
    for r in rows:
        for f in ROW_FIELDS:
            v = items.get(getattr(r, f, None))
            if v is None:
                continue
            if v.candidate_sku_id != sku_id:
                from ddm_v2.errors.registry import ErrorCode
                from ddm_v2.exceptions import ValidationError

                raise ValidationError(
                    "這個候選物件屬於別的 SKU",
                    detail={"code": ErrorCode.VOCAB_CANDIDATE_OTHER_SKU, "field": f, "vocab_id": str(v.id)},
                )
            # 被合併掉的已在上面改指；這裡只剩候選本身


async def resolve_for_field(
    session: AsyncSession, *, sku_id: uuid.UUID, field: str, text: str, source: str, name_en: str | None = None,
) -> tuple[WorkVocabItem | None, WorkVocabItem | None]:
    """列上某一格的文字 → (詞彙, 類別不符的詞彙)。

    同名的物件不分類別找（ADR-043 D5）；找到的類別是這一格可選的就用它，不是就回 (None, 它)：不連、不另建同名物件。
    都沒找到就用這一格的預設類別建候選（從哪裡／到哪裡寫「手」類詞時建成手）。"""
    name = clean_name(text)
    if not name:
        return None, None
    item = await resolve(session, sku_id=sku_id, kind=vk.default_kind(field, name), text=name, source=source,
                         name_en=name_en, prefer=vk.FIELD_KINDS[field])
    if item is not None and not vk.allowed(field, item.kind):
        return None, item
    return item, None


async def resolve(
    session: AsyncSession, *, sku_id: uuid.UUID, kind: str, text: str, source: str, name_en: str | None = None,
    prefer: tuple[str, ...] = (),
) -> WorkVocabItem | None:
    """文字 → 詞彙（正式或候選）。空字串回 None。

    比對不分類別（零件、地點、工具一組；手一組）：對到的可能是別的類別（同一個東西）；`prefer` 決定多筆同名時先取哪類。
    都沒對到才以 `kind` 建候選。"""
    kind = vk.canonical(kind)
    if kind not in KINDS:
        raise ValueError(f"kind {kind!r} cannot hold candidates")
    if source not in SOURCES:
        raise ValueError(f"source {source!r}")
    name = clean_name(text)
    if not name:
        return None
    key = normalize(name)
    group = _group(kind)
    prefer = prefer or (kind,)
    hit = await _active_match(session, group, key, prefer)
    if hit is not None:
        return hit
    pool = [c for c in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.kind.in_(group), WorkVocabItem.status == "candidate",
                                    WorkVocabItem.candidate_sku_id == sku_id, WorkVocabItem.deleted_at.is_(None))
        .order_by(WorkVocabItem.created_at, WorkVocabItem.id)
    )).scalars() if key in names_of(c)]
    ids = await identities(session, pool) if pool else {}
    # 同 SKU、同組、同中文名一律共用，即使那個中文是未確認的機器譯名：唯一索引不允許兩筆並存（ADR-043 D5 追記）
    same = [c for c in pool if key in ids[c.id] or normalize(c.name_zh) == key]
    if same:
        c = next((x for x in same if x.kind in prefer), same[0])
        # AI 推定的候選之後在句子裡被明寫：來源升級成明寫（推定只在完全沒有明寫來源時保留）
        if c.candidate_source == "ai_inferred" and source != "ai_inferred":
            c.candidate_source = source
        return c
    item = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=name, name_en=name_en, status="candidate",
                         candidate_sku_id=sku_id, candidate_source=source, source_system="local")
    # 同名候選的唯一索引擋併發：另一個交易先建了就改拿它
    try:
        async with session.begin_nested():
            session.add(item)
            await session.flush()
    except IntegrityError:  # 唯一索引：另一個交易先建了同名候選，重查即可
        # 唯一索引：零件與地點同一組、工具與手各自一組（v2_0063）
        index_group = (vk.PART, vk.PLACE) if kind in (vk.PART, vk.PLACE) else (kind,)
        again = (await session.execute(
            select(WorkVocabItem).where(WorkVocabItem.kind.in_(index_group), WorkVocabItem.status == "candidate",
                                        WorkVocabItem.candidate_sku_id == sku_id, WorkVocabItem.deleted_at.is_(None),
                                        func.lower(WorkVocabItem.name_zh) == name.lower())
        )).scalars().first()
        if again is None:
            raise
        return again
    return item


async def promote_for_worksheet(session: AsyncSession, worksheet_id: uuid.UUID, *, actor: str) -> dict[str, int]:
    """核准時：這份工時表列上用到的候選升格成正式主數據（同名正式詞彙已存在時改指過去）。回傳統計。

    呼叫端已鎖住工時表（先工時表、後詞彙）。列上若指到別的 SKU 的候選或已刪的候選 → 422（不該發生：存檔已擋）。
    """
    rows = (await session.execute(select(WiRow).where(WiRow.worksheet_id == worksheet_id))).scalars().all()
    ids = {getattr(r, f) for r in rows for f in ROW_FIELDS if getattr(r, f) is not None}
    if not ids:
        return {"promoted": 0, "merged": 0}
    ws = await session.get(MostWorksheet, worksheet_id)
    sku_id = await sku_of_worksheet(session, worksheet_id)
    cands = (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(ids), WorkVocabItem.status == "candidate")
        .order_by(WorkVocabItem.id).with_for_update()
    )).scalars().all()
    for c in cands:
        if c.candidate_sku_id != sku_id or c.deleted_at is not None:
            from ddm_v2.errors.registry import ErrorCode
            from ddm_v2.exceptions import ValidationError

            raise ValidationError(
                "工時表列上有別的 SKU 的候選物件或已刪除的候選，請重新選擇物件後存檔",
                detail={"code": ErrorCode.VOCAB_CANDIDATE_OTHER_SKU, "vocab_id": str(c.id),
                        "worksheet_id": str(ws.id) if ws else None},
            )
    now = datetime.now(timezone.utc)
    promoted = merged = 0
    for c in cands:
        hit = None
        for key in sorted((await identities(session, [c]))[c.id]):  # 機器譯名不參與：碰巧同名不能被併到別的詞彙
            # 升格時不跨工具／非工具合併：會悄悄改變這一版 LB 匯出的工具持有判定
            same = (vk.TOOL,) if c.kind == vk.TOOL else tuple(k for k in _group(c.kind) if k != vk.TOOL)
            hit = await _active_match(session, same, key, (c.kind,))
            if hit is not None:
                break
        if hit is not None:
            # 其間有人建了同名（或同義詞相同）的正式詞彙：改指過去
            await merge_into(session, c, hit)
            merged += 1
        else:
            c.status = "active"
            c.candidate_sku_id = None
            c.promoted_at = now
            c.promoted_by = actor
            promoted += 1
    await session.flush()
    return {"promoted": promoted, "merged": merged}


async def _repoint_drafts(session: AsyncSession, ws_ids: list[uuid.UUID], old: uuid.UUID, new: uuid.UUID) -> None:
    if not ws_ids:
        return
    s_old = str(old)
    for d in (await session.execute(
        select(WiDraftRow).where(WiDraftRow.worksheet_id.in_(ws_ids), WiDraftRow.status != "committed")
    )).scalars():
        content = dict(d.content or {})
        changed = False
        for field in ROW_FIELDS:
            if content.get(field) == s_old:
                content[field] = str(new)
                changed = True
        if changed:
            d.content = content


async def draft_worksheets_using(session: AsyncSession, vocab_id: uuid.UUID) -> list[uuid.UUID]:
    """列或未寫入草稿用到這個詞彙的草稿版本工時表（依 id 排序：鎖的順序固定）。"""
    from sqlalchemy import or_

    drafts = select(MostWorksheet.id).join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id).where(
        ProcessVersion.status == "draft")
    s_id = str(vocab_id)
    a = set((await session.execute(select(WiRow.worksheet_id).distinct().where(
        WiRow.worksheet_id.in_(drafts), or_(*(getattr(WiRow, f) == vocab_id for f in ROW_FIELDS))))).scalars())
    b = set((await session.execute(select(WiDraftRow.worksheet_id).distinct().where(
        WiDraftRow.worksheet_id.in_(drafts), WiDraftRow.status != "committed",
        or_(*(WiDraftRow.content[f].astext == s_id for f in ROW_FIELDS))))).scalars())
    return sorted(a | b, key=str)


async def lock_worksheets(session: AsyncSession, ids: list[uuid.UUID]) -> None:
    if ids:
        await session.execute(
            select(MostWorksheet.id).where(MostWorksheet.id.in_(ids)).order_by(MostWorksheet.id).with_for_update())


async def split_for_kind(session: AsyncSession, v: WorkVocabItem, kind: str, *, actor: str) -> tuple[WorkVocabItem, dict]:
    """改類別、但已凍結（已核准、已退役）版本用到它，而且改到或改離工具（ADR-043〈改類別：另建新物件〉，Howard 2026-12-21 選 B）。

    - 另建一個新類別的正式詞彙：同名、同英文、同義詞、外部碼以外的屬性都帶過去；英文覆核狀態也複製一份。
    - **所有草稿版本**的工時表列、未寫入草稿（`content` 與 `parse_snapshot.objects`）改指新的，被改到的工時表重算 `content_hash`。
    - 舊的軟刪並記 `merged_into` 新的、保留自己的類別：已凍結版本的列不改指，LB 匯出（看舊詞彙的 `kind`）不變。
    - 歸區：舊的歸區中新類別也能歸的，複製給新的（每個設置版本）；不能歸的（例：零件在拿料區 → 工具）不帶，回報 `zones_not_carried`。
    - 外部碼移給新的（舊的記在 `attributes.external_code_was`）：DSX、同義詞以外部碼找詞彙，要找到現行的那一筆。
    - 改到的工時表刪掉已存的距離建議（端點類別變了，要重算）。
    呼叫端已依「先工時表、後詞彙」鎖住用到它的草稿工時表（`draft_worksheets_using`、`lock_worksheets`）與 `v`。
    只處理正式詞彙（候選不會被已凍結版本用到：核准時已升格）。回傳 (新詞彙, 統計)。
    """
    from ddm_v2.models.v2.distance import WiRowDistanceSuggestion

    if v.status != "active":
        raise ValueError("split_for_kind only applies to approved (active) vocabulary")
    from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone, ZoneCategory
    from ddm_v2.services.v2.worksheet_revision import content_hash_from_read, set_content_hash
    from ddm_v2.services.v2.worksheet_service import read_worksheet

    attrs = {k: x for k, x in (v.attributes or {}).items() if k not in ("merged_into", "split_from", "auto_translate")}
    ext_code = v.external_code
    if ext_code:
        v.external_code = None  # 外部碼唯一：先讓出來
        await session.flush()
    new = WorkVocabItem(id=uuid.uuid4(), kind=kind, name_zh=v.name_zh, name_en=v.name_en, site_id=v.site_id,
                        source_system=v.source_system, status="active", is_active=v.is_active, external_code=ext_code,
                        candidate_source=v.candidate_source, promoted_at=datetime.now(timezone.utc), promoted_by=actor,
                        attributes={**attrs, "split_from": str(v.id)})
    session.add(new)
    await session.flush()
    from ddm_v2.services.v2 import i18n_service

    await i18n_service.copy_review_states(session, entity_type="vocab_item", from_scope=str(v.id), to_scope=str(new.id))
    ws_ids = await draft_worksheets_using(session, v.id)
    touched: set[uuid.UUID] = set(ws_ids)
    n_rows = 0
    if ws_ids:
        for field in ROW_FIELDS:
            col = getattr(WiRow, field)
            hit = (await session.execute(
                update(WiRow).where(col == v.id, WiRow.worksheet_id.in_(ws_ids)).values({field: new.id})
                .returning(WiRow.worksheet_id))).scalars().all()
            n_rows += len(hit)
            touched |= set(hit)
        await _repoint_drafts(session, ws_ids, v.id, new.id)
        s_old = str(v.id)
        for d in (await session.execute(select(WiDraftRow).where(
                WiDraftRow.worksheet_id.in_(ws_ids), WiDraftRow.status != "committed"))).scalars():
            objs = (d.parse_snapshot or {}).get("objects")
            if isinstance(objs, dict) and any(isinstance(o, dict) and o.get("vocab_id") == s_old for o in objs.values()):
                d.parse_snapshot = {**d.parse_snapshot, "objects": {
                    k: ({**o, "vocab_id": str(new.id)} if isinstance(o, dict) and o.get("vocab_id") == s_old else o)
                    for k, o in objs.items()}}
    carried = dropped = 0
    for oz, code in (await session.execute(
        select(SkuObjectZone, ZoneCategory.code).join(SkuZone, SkuZone.id == SkuObjectZone.zone_id)
        .join(ZoneCategory, ZoneCategory.id == SkuZone.category_id).where(SkuObjectZone.vocab_item_id == v.id)
    )).all():
        if vk.zone_allowed(kind, code):
            session.add(SkuObjectZone(layout_version_id=oz.layout_version_id, vocab_item_id=new.id, zone_id=oz.zone_id,
                                      object_x=oz.object_x, object_y=oz.object_y, object_z=oz.object_z,
                                      assigned_by=actor))
            carried += 1
        else:
            dropped += 1
    v.deleted_at = datetime.now(timezone.utc)
    v.is_active = False
    v.attributes = {**(v.attributes or {}), "merged_into": str(new.id), "split_for_kind": kind,
                    **({"external_code_was": ext_code} if ext_code else {})}
    if touched:
        await session.execute(delete(WiRowDistanceSuggestion).where(WiRowDistanceSuggestion.worksheet_id.in_(touched)))
    await session.flush()
    for wid in sorted(touched):
        await set_content_hash(session, worksheet_id=wid,
                               content_hash=content_hash_from_read(await read_worksheet(session, wid)))
    return new, {"rows": n_rows, "worksheets": len(touched), "zones_carried": carried, "zones_not_carried": dropped}

