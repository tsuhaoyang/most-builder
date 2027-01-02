"""依區域座標算距離建議，並在使用者確認後套用到工時表（ADR-038 D5.2 步驟 3–4、D5.6 修訂，W7b）。

端點（沿用 DSX 現行語句模型）：
- `a0`＝人 → 「從哪裡」（沒有 from 時用 object）
- `a3`（GM）／`m3`（CM）＝從哪裡 → 到哪裡
- `a6`＝到哪裡 → 人
人的位置：最近一次 DSX 同步有作業員身體中心就用它（`dsx_operator`，ADR-041 §3.5）；沒有才用作業員站位（站內座標原點）
＋人端偏移（`person_offset`，建模政策；ADR-040 起新版本預設身體中心 95 cm，舊版本沒有設定時肩高 140 cm）。物件的位置：
歸區時有物件座標就用它（`object_coordinate`），否則用所屬區域的中心（`zone_center`，ADR-038 D5.5；中心由 DSX 區域同步而來）。距離一律直線 3D（ADR-031 D5）。

依物件類別找座標（ADR-043 D2）：
- 地點、工具：它自己的歸區（同上）。
- 零件當 GM 的目標物（去拿它）：它自己的歸區（拿料區）。
- 零件其他情況（GM 的從哪裡／到哪裡；CM 的目標物／從哪裡／到哪裡）：零件已在產品上、產品在治具上 → 治具區中心（`fixture_for_part`）。
  釘住的版本只有一個治具區就用它；多個時用工時表的預設治具（`default_fixture_zone_id`），沒指定 → 需 IE 裁決（`fixture_ambiguous`）；
  沒有治具區 → 算不出來（`no_fixture_zone`）。
- 手（到哪裡＝手上、從哪裡＝從手上）：不是座標 → 需 IE 裁決（`to_hand`／`from_hand`）。
- 起點與終點在同一個區域、而且至少一端是產品上的零件（`fixture_for_part`；例：從機殼拆螺絲放到治具上）：
  A3／M3 不算 0，需 IE 裁決（`same_fixture_endpoints`）。
- 被合併掉的詞彙（v2_0063、`attributes.merged_into`）用保留者的類別與歸區。

填哪個欄位（D5.6 (b)(c)）：
- a0／a3：≤ 門檻填 `reach_cm`，> 門檻填 `foot_cm`。
- a6：≤ 門檻填 `reach_cm`；> 門檻標「需 IE 裁決」（A6 不得填 foot，不自動改填、不歸零）。
- m3：只填唯一一個 ladder 動詞分量的 `distance_cm`；> 75 cm 標「需 IE 裁決」（引擎視為錯誤，不截斷，ADR-031 I5）；
  沒有 M 動作、有多個 ladder 分量、或有腳步類分量（距離由 IE 填）也標「需 IE 裁決」。M 動作全部是 TMU 不依距離的類型
  （固定值、手轉、旋轉）→ 不需要距離（`not_needed`，不存建議、不擋套用；2026-12-21 驗收）。
  CM 沒寫到哪裡、起點也是目標物（同一點）→ ladder 的 M3 交 IE（`m_destination_missing`），不算 0。

MOST 只算公分；TMU 一律由引擎在套用（整份存檔）時算（ADR-031 I1）。建議存在 `wi_row_distance_suggestions`，
套用前重新計算一次，和使用者看到的不同就拒絕（409），不會套用使用者沒看過的值。
"""
from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.distance import WiRowDistanceSuggestion
from ddm_v2.models.v2.policy import ModelingPolicyVersion
from ddm_v2.models.v2.rule_set import RuleSet
from ddm_v2.models.v2.worksheet import LevelEntry, MostCycle, MostWorksheet, ProcessVersion, WiRow
from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone, ZoneCategory
from ddm_v2.most_engine import load_rule_set_from_db
from ddm_v2.schemas.v2.most import CycleIn
from ddm_v2.schemas.v2.worksheet import LevelFieldsIn, WiRowSaveIn, WorksheetSaveIn
from ddm_v2.services.v2 import layout_service as ls
from ddm_v2.services.v2 import vocab_kinds as vk
from ddm_v2.services.v2.policy_service import distance_settings

FIXTURE_FOR_PART = "fixture_for_part"
NOT_NEEDED = "not_needed"  # m3：M 動作不是 ladder，不需要距離
M_MAX_CM = 75.0  # 引擎 ladder 值表上限（超過是錯誤，不是飽和）
ROUND_DIGITS = 1


class WorksheetNotFound(Exception):
    pass


class NotEditable(Exception):
    pass


class NotApplicable(Exception):
    """要套用的列有格位不是 `suggested`（需 IE 裁決、算不出來），或根本沒有建議。"""

    def __init__(self, rows: dict[uuid.UUID, str]) -> None:
        self.rows = rows
        super().__init__(f"{len(rows)} 列的距離建議不能直接套用")


class SuggestionChanged(Exception):
    """重新計算的結果和使用者看到的不同（區域、歸區、快照或列內容變了），要重新算再確認。"""

    def __init__(self, rows: Sequence[uuid.UUID]) -> None:
        self.rows = sorted(rows, key=str)
        super().__init__(f"{len(self.rows)} 列的距離建議已改變，請重新計算後再確認")


# ── 純計算 ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Endpoint:
    role: str  # person｜from｜object｜to
    vocab_item_id: uuid.UUID | None = None
    zone_id: uuid.UUID | None = None
    point: tuple[float, float, float] | None = None
    source: str | None = None  # person_offset｜dsx_operator｜zone_center｜object_coordinate｜fixture_for_part（ADR-043）
    point_source: str | None = None  # DSX：dsx_zone（區域中心）；舊快照：anchor｜station_local
    layout_version_id: uuid.UUID | None = None  # zone_center 時：中心座標來自哪一版設置
    reason: str | None = None  # 沒有座標時：endpoint_missing｜not_assigned｜zone_not_synced｜no_fixture_zone｜fixture_ambiguous｜to_hand
    needs_ie: bool = False  # 沒有座標、而且要 IE 裁決（不是「還沒歸區」這種補了就好的情況）

    def as_json(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "vocab_item_id": str(self.vocab_item_id) if self.vocab_item_id else None,
            "zone_id": str(self.zone_id) if self.zone_id else None,
            "point": list(self.point) if self.point else None,
            "source": self.source, "point_source": self.point_source,
            "layout_version_id": str(self.layout_version_id) if self.layout_version_id else None, "reason": self.reason,
        }


@dataclass(frozen=True)
class SlotSuggestion:
    slot: str
    status: str  # suggested｜needs_ie｜unavailable
    field: str | None
    distance_cm: float | None
    reason: str | None
    start: Endpoint
    end: Endpoint

    def key(self) -> tuple[Any, ...]:
        """比對「使用者看到的」與「現在算的」是否相同用。"""
        return (self.slot, self.status, self.field, self.distance_cm, self.reason,
                self.start.point, self.end.point)


def _round(d: float) -> float:
    return round(d, ROUND_DIGITS)


def suggest_slot(
    slot: str,
    start: Endpoint,
    end: Endpoint,
    *,
    threshold_cm: float,
    ladder_components: int | None = None,
    m_distance_free: bool = False,
    m_foot: bool = False,
) -> SlotSuggestion:
    """一格的建議。純函式。m3 用：`ladder_components`＝ladder 動詞分量數；`m_distance_free`＝有 M 動作且全部是
    TMU 不依距離的類型（固定值、手轉、旋轉）；`m_foot`＝有腳步類分量（距離由 IE 填）。"""
    if slot == "m3" and m_distance_free:
        return SlotSuggestion(slot, NOT_NEEDED, None, None, "m_not_ladder", start, end)
    if slot == "m3" and m_foot:
        return SlotSuggestion(slot, "needs_ie", None, None, "m_foot_distance", start, end)
    if (slot == "m3" and end.role == "to" and end.vocab_item_id is not None
            and end.vocab_item_id == start.vocab_item_id and start.role == "object"):
        # CM 沒寫到哪裡（終點補成目標物）、起點也是目標物：同一點，不能算成 0
        return SlotSuggestion(slot, "needs_ie", None, None, "m_destination_missing", start, end)
    if start.point is None or end.point is None:
        missing = start if start.point is None else end
        return SlotSuggestion(slot, "needs_ie" if missing.needs_ie else "unavailable", None, None, missing.reason,
                              start, end)
    if (slot in ("a3", "m3") and FIXTURE_FOR_PART in (start.source, end.source)
            and start.zone_id is not None and start.zone_id == end.zone_id):
        # 產品上的零件與同一個治具區（另一個零件或歸在治具區的地點）：同一個中心算出 0，但實際不是 0（ADR-043 D2）
        return SlotSuggestion(slot, "needs_ie", None, None, "same_fixture_endpoints", start, end)
    # 用原始距離比門檻與 75 cm，只在記錄與寫入時取到 0.1 cm（不讓取整把 70.04 悄悄算成 ≤ 70）
    raw = math.dist(start.point, end.point)
    d = _round(raw)
    if slot == "m3":
        if ladder_components != 1:
            reason = "m_component_missing" if not ladder_components else "m_components_multiple"
            return SlotSuggestion(slot, "needs_ie", None, d, reason, start, end)
        if raw > M_MAX_CM:
            return SlotSuggestion(slot, "needs_ie", None, d, "m_over_75", start, end)
        return SlotSuggestion(slot, "suggested", "distance_cm", d, None, start, end)
    if raw <= threshold_cm:
        return SlotSuggestion(slot, "suggested", "reach_cm", d, None, start, end)
    if slot == "a6":
        return SlotSuggestion(slot, "needs_ie", None, d, "a6_over_threshold", start, end)
    return SlotSuggestion(slot, "suggested", "foot_cm", d, None, start, end)


def suggest_row(
    seq: str,
    *,
    person: Endpoint,
    origin: Endpoint,
    destination: Endpoint,
    threshold_cm: float,
    ladder_components: int,
    m_distance_free: bool = False,
    m_foot: bool = False,
) -> list[SlotSuggestion]:
    """一列的建議：GM → a0、a3、a6；CM → a0、m3、a6。"""
    out = [suggest_slot("a0", person, origin, threshold_cm=threshold_cm)]
    if seq == "CM":
        out.append(suggest_slot("m3", origin, destination, threshold_cm=threshold_cm,
                                ladder_components=ladder_components, m_distance_free=m_distance_free, m_foot=m_foot))
    else:
        out.append(suggest_slot("a3", origin, destination, threshold_cm=threshold_cm))
    out.append(suggest_slot("a6", destination, person, threshold_cm=threshold_cm))
    return out


def apply_to_cycle(cycle: dict[str, Any], suggestions: Sequence[SlotSuggestion], ladder_codes: set[str]) -> dict[str, Any]:
    """把 `suggested` 的格位寫進 cycle 的複本（A 格：目標欄位寫入、另一個距離欄位清 0；m3：唯一 ladder 分量）。"""
    out = {**cycle}
    for s in suggestions:
        if s.status != "suggested" or s.distance_cm is None:
            continue
        if s.slot == "m3":
            m3 = dict(out.get("m3") or {})
            comps = [dict(c) for c in (m3.get("m_components") or [])]
            for c in comps:
                if c.get("verb_code") in ladder_codes:
                    c["distance_cm"] = s.distance_cm
            m3["m_components"] = comps
            out["m3"] = m3
            continue
        a = dict(out.get(s.slot) or {})
        a["reach_cm"] = s.distance_cm if s.field == "reach_cm" else 0
        a["foot_cm"] = s.distance_cm if s.field == "foot_cm" else 0
        out[s.slot] = a
    return out


# ── 讀資料、算、存 ──────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _worksheet_context(session: AsyncSession, worksheet_id: uuid.UUID, *, lock: bool = False):
    stmt = select(MostWorksheet).where(MostWorksheet.id == worksheet_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    ws = (await session.execute(stmt)).scalar_one_or_none()
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    if pv is None:
        raise WorksheetNotFound(str(worksheet_id))
    return ws, pv


@dataclass
class Locator:
    """SKU 的物件 → 端點（座標與出處）。"""

    zones: dict[uuid.UUID, SkuZone]
    assignments: dict[uuid.UUID, SkuObjectZone]
    # 這一版設置的作業員身體中心（DSX 沒給為 None）
    operator: tuple[float, float, float] | None = None
    layout_version_id: uuid.UUID | None = None
    # ADR-043：詞彙類別、被合併掉的詞彙 → 保留者、區域類型、工時表的預設治具
    kinds: dict[uuid.UUID, str] = field(default_factory=dict)
    merged: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    zone_types: dict[uuid.UUID, str] = field(default_factory=dict)
    default_fixture_zone_id: uuid.UUID | None = None

    def canonical(self, vocab_id: uuid.UUID) -> uuid.UUID:
        return self.merged.get(vocab_id, vocab_id)

    def kind_of(self, vocab_id: uuid.UUID | None) -> str | None:
        return self.kinds.get(self.canonical(vocab_id)) if vocab_id else None

    def fixture_zone(self) -> tuple[SkuZone | None, str | None]:
        """(治具區, 找不到時的理由)。"""
        fx = [z for z in self.zones.values() if self.zone_types.get(z.id) == "fixture"]
        if self.default_fixture_zone_id is not None:
            hit = next((z for z in fx if z.id == self.default_fixture_zone_id), None)
            if hit is not None:
                return hit, None
        if len(fx) == 1:
            return fx[0], None
        return None, ("no_fixture_zone" if not fx else "fixture_ambiguous")

    def person(self, settings: dict[str, Any]) -> Endpoint:
        """人的位置：有 DSX 作業員身體中心就用它，否則用建模政策的人端偏移。"""
        if self.operator is not None:
            return Endpoint("person", point=self.operator, source="dsx_operator")
        ox, oy, oz = (float(v) for v in settings["person_offset_cm"])
        return Endpoint("person", point=(ox, oy, oz), source="person_offset")

    def endpoint(self, role: str, vocab_id: uuid.UUID | None, seq: str = "GM") -> Endpoint:
        """`role`：from｜object｜to（列上的格）；`seq`：GM｜CM。座標依物件類別與角色找（ADR-043 D2，見模組說明）。"""
        if vocab_id is None:
            return Endpoint(role, reason="endpoint_missing")
        kind = self.kind_of(vocab_id)
        if kind == vk.HAND:
            return Endpoint(role, vocab_id, reason="from_hand" if role == "from" else "to_hand", needs_ie=True)
        if vk.uses_fixture(kind, role, seq):
            z, why = self.fixture_zone()
            if z is None:
                return Endpoint(role, vocab_id, reason=why, needs_ie=why == "fixture_ambiguous")
            return Endpoint(role, vocab_id, z.id, (float(z.center_x), float(z.center_y), float(z.center_z)),
                            FIXTURE_FOR_PART, "dsx_zone", self.layout_version_id)
        a = self.assignments.get(self.canonical(vocab_id))
        if a is None:
            return Endpoint(role, vocab_id, reason="not_assigned")
        if a.object_x is not None and a.object_y is not None and a.object_z is not None:
            return Endpoint(role, vocab_id, a.zone_id, (float(a.object_x), float(a.object_y), float(a.object_z)),
                            "object_coordinate")
        z = self.zones.get(a.zone_id)
        if z is None:  # 版本裡的區域不可變、歸區有複合 FK，理論上不會發生；防禦
            return Endpoint(role, vocab_id, a.zone_id, reason="zone_not_synced")
        return Endpoint(role, vocab_id, z.id, (float(z.center_x), float(z.center_y), float(z.center_z)),
                        "zone_center", "dsx_zone", self.layout_version_id)


def cm_destination(loc: Locator, seq: str, to_id: uuid.UUID | None, object_id: uuid.UUID | None) -> Endpoint:
    """終點。CM 沒寫到哪裡時，動作就在目標物上進行（例：按壓 Fan、鎖螺絲）：A6 從目標物的位置回來（2026-12-21 驗收）。"""
    if seq == "CM" and to_id is None and object_id is not None:
        e = loc.endpoint("object", object_id, seq)
        return Endpoint("to", e.vocab_item_id, e.zone_id, e.point, e.source, e.point_source, e.layout_version_id,
                        e.reason, e.needs_ie)
    return loc.endpoint("to", to_id, seq)


async def locator(session: AsyncSession, layout_version_id: uuid.UUID | None, ws: MostWorksheet | None = None,
                  ) -> Locator:
    """某一版設置的物件 → 端點。沒有版本（SKU 還沒有任何設置）時什麼都找不到：端點回 not_assigned。

    `ws`：載入這份工時表（列與未寫入草稿）用到的詞彙類別、合併對應，與預設治具（ADR-043）。沒給時不知道類別，
    一律用物件自己的歸區（舊行為）。"""
    if layout_version_id is None:
        loc = Locator({}, {}, None, None)
    else:
        zones = {z.id: z for z in await ls.zones_of(session, layout_version_id)}
        assignments = {a.vocab_item_id: a for a in (await session.execute(
            select(SkuObjectZone).where(SkuObjectZone.layout_version_id == layout_version_id)
        )).scalars()}
        op = ls.operator_point(await ls.get_version(session, layout_version_id))
        types = dict((await session.execute(
            select(SkuZone.id, ZoneCategory.code).join(ZoneCategory, ZoneCategory.id == SkuZone.category_id)
            .where(SkuZone.layout_version_id == layout_version_id)
        )).all())
        loc = Locator(zones, assignments, (op["x"], op["y"], op["z"]) if op else None, layout_version_id,
                      zone_types=types)
    if ws is not None:
        loc.default_fixture_zone_id = ws.default_fixture_zone_id
        await load_vocab(session, loc, await worksheet_vocab_ids(session, ws.id))
    return loc


async def worksheet_vocab_ids(session: AsyncSession, worksheet_id: uuid.UUID) -> set[uuid.UUID]:
    """工時表列與未寫入草稿用到的詞彙。"""
    from ddm_v2.models.v2.wi_draft import WiDraftRow

    ids: set[uuid.UUID] = set()
    for row in (await session.execute(
        select(*(getattr(WiRow, f) for f in vk.ROW_FIELDS)).where(WiRow.worksheet_id == worksheet_id)
    )).all():
        ids.update(v for v in row if v)
    for content in (await session.execute(
        select(WiDraftRow.content).where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status != "committed")
    )).scalars():
        for f in vk.ROW_FIELDS:
            raw = (content or {}).get(f)
            if raw:
                try:
                    ids.add(uuid.UUID(str(raw)))
                except ValueError:
                    continue
    return ids


async def load_vocab(session: AsyncSession, loc: Locator, ids: set[uuid.UUID]) -> None:
    """把詞彙類別與合併對應（被併掉的 → 保留者，保留者的類別）載進定位器。"""
    from ddm_v2.models.v2.vocab import WorkVocabItem

    todo = set(ids) - set(loc.kinds)
    for _ in range(3):  # merged_into 理論上只有一層；防禦性地多走兩層
        if not todo:
            break
        nxt: set[uuid.UUID] = set()
        for vid, kind, attrs, deleted in (await session.execute(
            select(WorkVocabItem.id, WorkVocabItem.kind, WorkVocabItem.attributes, WorkVocabItem.deleted_at)
            .where(WorkVocabItem.id.in_(list(todo)))
        )).all():
            loc.kinds[vid] = kind
            into = (attrs or {}).get("merged_into") if deleted is not None else None
            if into:
                try:
                    target = uuid.UUID(str(into))
                except ValueError:
                    continue
                loc.merged[vid] = target
                if target not in loc.kinds:
                    nxt.add(target)
        todo = nxt
    # 多層合併壓平
    for k in list(loc.merged):
        seen = {k}
        t = loc.merged[k]
        while t in loc.merged and t not in seen:
            seen.add(t)
            t = loc.merged[t]
        loc.merged[k] = t


async def m_verb_kinds(session: AsyncSession, cycles: Sequence[dict[str, Any]], ws: MostWorksheet) -> dict[str, str]:
    """M 動詞代碼 → 計價類型（ladder／foot／fixed／hand／rotate），取自存檔時會用的同一個規則版本
    （第一列的 rule_set_code；沒有就用工時表預設）。"""
    code = next((c.get("rule_set_code") for c in cycles if c.get("rule_set_code")), None)
    if code is None and ws.default_rule_set_id:
        rs = await session.get(RuleSet, ws.default_rule_set_id)
        code = rs.code if rs else None
    if code is None:
        return {}
    data = await load_rule_set_from_db(session, code)
    return {c: kind for c, (kind, _fixed) in data.m_verbs.items()}


async def ladder_codes(session: AsyncSession, cycles: Sequence[dict[str, Any]], ws: MostWorksheet) -> set[str]:
    """ladder 類 M 動詞代碼（同 `m_verb_kinds`）。"""
    return {c for c, k in (await m_verb_kinds(session, cycles, ws)).items() if k == "ladder"}


# TMU 不依距離的 M 計價類型（固定值、手轉角度、旋轉）；ladder 與 foot 要距離
DISTANCE_FREE_M_KINDS = frozenset({"fixed", "hand", "rotate"})


def m_shape(cycle: dict[str, Any], kinds: dict[str, str]) -> tuple[int, bool, bool]:
    """(ladder 分量數, 全部是不依距離的類型, 有腳步類分量)。不認得的動詞當成要距離（不放行）。"""
    comps = (cycle.get("m3") or {}).get("m_components") or []
    ks = [kinds.get(c.get("verb_code") or "") for c in comps]
    return (sum(1 for k in ks if k == "ladder"), bool(ks) and all(k in DISTANCE_FREE_M_KINDS for k in ks),
            any(k == "foot" for k in ks))


async def _compute(
    session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion
) -> tuple[dict[uuid.UUID, list[SlotSuggestion]], dict[str, Any], uuid.UUID | None, uuid.UUID | None]:
    policy = await session.get(ModelingPolicyVersion, ws.modeling_policy_version_id) if ws.modeling_policy_version_id else None
    settings, _source = distance_settings(policy)
    threshold = float(settings["reach_foot_threshold_cm"])
    # 只用這份工時表釘住的設置版本；沒釘＝沒有設置（不回退 SKU 最新版，不自動釘版；ADR-047 D6）
    layout_version_id = await ls.ensure_pinned(session, ws, pv)
    loc = await locator(session, layout_version_id, ws)
    person = loc.person(settings)
    rows = (await session.execute(
        select(WiRow, MostCycle).join(MostCycle, MostCycle.wi_row_id == WiRow.id)
        .where(WiRow.worksheet_id == ws.id).order_by(WiRow.seq_no)
    )).all()
    mkinds = await m_verb_kinds(session, [c.slot_inputs or {} for _w, c in rows], ws)
    out: dict[uuid.UUID, list[SlotSuggestion]] = {}
    for wr, cyc in rows:
        cycle = cyc.slot_inputs or {}
        seq = cyc.seq_kind or cycle.get("seq") or "GM"
        origin = (loc.endpoint("from", wr.from_vocab_id, seq) if wr.from_vocab_id
                  else loc.endpoint("object", wr.object_vocab_id, seq))
        destination = cm_destination(loc, seq, wr.to_vocab_id, wr.object_vocab_id)
        n_ladder, free, foot = m_shape(cycle, mkinds)
        out[wr.id] = suggest_row(seq, person=person, origin=origin, destination=destination, threshold_cm=threshold,
                                 ladder_components=n_ladder, m_distance_free=free, m_foot=foot)
    return out, settings, layout_version_id, policy.id if policy else None


async def outdated_rows(session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion) -> list[uuid.UUID]:
    """距離是系統算的（`confirmed`），但和目前的區域對不上的已寫入列，依表上順序（2027-01-02 裁決 1(a)：核准時擋下）。

    用和「套用」同一套計算比對，不另外記「區域搬過」：搬走又搬回、或搬了但距離沒變的列不算。人標「手動」「此動作無距離」的列不看。
    物件現在沒歸區、或工時表沒有工作站設置時沒有依據可比，不算對不上（裁決 1(d)：只提醒）。"""
    from ddm_v2.services.v2.worksheet_service import distance_inputs

    rows = list((await session.execute(
        select(WiRow.id, WiRow.distance_status, MostCycle.slot_inputs).join(MostCycle, MostCycle.wi_row_id == WiRow.id)
        .where(WiRow.worksheet_id == ws.id).order_by(WiRow.seq_no)
    )).all())
    computed = [(r.id, r.slot_inputs) for r in rows if r.distance_status == "confirmed"]
    if not computed or ws.layout_version_id is None:
        return []
    fresh, _settings, _layout, _policy = await _compute(session, ws, pv)
    ladder = await ladder_codes(session, [r.slot_inputs or {} for r in rows], ws)  # 和 `_compute` 用同一組列決定規則版本
    no_basis = ("not_assigned", "endpoint_missing")
    out = []
    for row_id, cycle in computed:
        now = [s for s in fresh[row_id] if s.status != NOT_NEEDED and s.reason not in no_basis]
        was = cycle or {}
        if any(s.status != "suggested" for s in now) or (
                distance_inputs(apply_to_cycle(was, now, ladder), None, None, None) != distance_inputs(was, None, None, None)):
            out.append(row_id)
    return out


def _require_draft(pv: ProcessVersion) -> None:
    if pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")


async def compute_and_store(session: AsyncSession, worksheet_id: uuid.UUID, *, actor: str) -> list[WiRowDistanceSuggestion]:
    """重新算整份工時表的距離建議並存起來（取代舊的建議）。只在草稿版本可用。"""
    ws, pv = await _worksheet_context(session, worksheet_id, lock=True)
    _require_draft(pv)
    by_row, settings, layout_version_id, policy_id = await _compute(session, ws, pv)
    await session.execute(delete(WiRowDistanceSuggestion).where(WiRowDistanceSuggestion.worksheet_id == ws.id))
    now = _now()
    for row_id, items in by_row.items():
        for s in items:
            if s.status == NOT_NEEDED:
                continue  # 不需要距離的格（m3 非 ladder）：不存建議、不擋套用
            session.add(WiRowDistanceSuggestion(
                id=uuid.uuid4(), worksheet_id=ws.id, wi_row_id=row_id, slot=s.slot, status=s.status, field=s.field,
                distance_cm=Decimal(str(s.distance_cm)) if s.distance_cm is not None else None, reason=s.reason,
                endpoints={"from": s.start.as_json(), "to": s.end.as_json()}, layout_version_id=layout_version_id,
                threshold_cm=Decimal(str(settings["reach_foot_threshold_cm"])),
                person_offset_cm=list(settings["person_offset_cm"]), modeling_policy_version_id=policy_id,
                computed_by=actor, computed_at=now,
            ))
    await session.flush()
    return await list_suggestions(session, worksheet_id)


async def list_suggestions(session: AsyncSession, worksheet_id: uuid.UUID) -> list[WiRowDistanceSuggestion]:
    """存著的建議；只回仍存在的列（列被刪後留下的建議不顯示，下次計算時清掉）。"""
    await _worksheet_context(session, worksheet_id)
    existing = select(WiRow.id).where(WiRow.worksheet_id == worksheet_id)
    return list((await session.execute(
        select(WiRowDistanceSuggestion).where(
            WiRowDistanceSuggestion.worksheet_id == worksheet_id, WiRowDistanceSuggestion.wi_row_id.in_(existing)
        )
        .order_by(WiRowDistanceSuggestion.wi_row_id, WiRowDistanceSuggestion.slot)
    )).scalars())


def _stored_key(s: WiRowDistanceSuggestion) -> tuple[Any, ...]:
    def pt(e: dict[str, Any]) -> tuple[float, ...] | None:
        return tuple(e["point"]) if e.get("point") else None

    return (s.slot, s.status, s.field, float(s.distance_cm) if s.distance_cm is not None else None, s.reason,
            pt(s.endpoints.get("from") or {}), pt(s.endpoints.get("to") or {}))


async def save_payload_from_db(session: AsyncSession, worksheet_id: uuid.UUID) -> WorksheetSaveIn:
    """把目前的工時表原樣組成整份存檔的 payload（套用距離走既有存檔路徑，不另寫一套計算或寫入）。"""
    rows = (await session.execute(
        select(WiRow, MostCycle, LevelEntry)
        .join(MostCycle, MostCycle.wi_row_id == WiRow.id)
        .outerjoin(LevelEntry, LevelEntry.wi_row_id == WiRow.id)
        .where(WiRow.worksheet_id == worksheet_id).order_by(WiRow.seq_no)
    )).all()
    out: list[WiRowSaveIn] = []
    for wr, cyc, lv in rows:
        level = LevelFieldsIn() if lv is None else LevelFieldsIn(
            coefficient=float(lv.coefficient), ascription=lv.ascription, level=lv.level,
            countersignature=lv.countersignature, parent_countersignature=lv.parent_countersignature,
            order=lv.order_in_group, number=lv.number, number_count=lv.number_count,
            machine_count=lv.machine_count, manpower=lv.manpower, worker_cub=lv.worker_cub, offline=lv.offline,
            segment=lv.segment, station_pin=lv.station_pin, is_general=lv.is_general, general_role=lv.general_role,
            merge_lock=lv.merge_lock, action_type=lv.action_type, machine_unattended=lv.machine_unattended,
        )
        out.append(_StoredRow(
            id=wr.id, seq_no=wr.seq_no, sub_activity=wr.sub_activity, key_parts=wr.key_parts, hand=wr.hand,
            object_vocab_id=wr.object_vocab_id, from_vocab_id=wr.from_vocab_id, to_vocab_id=wr.to_vocab_id,
            tool_vocab_id=wr.tool_vocab_id, component_vocab_id=wr.component_vocab_id,
            frequency=float(wr.frequency), simo_group_id=wr.simo_group_id,
            narrative=cyc.narrative_zh, wi_group=wr.wi_group, distance_status=wr.distance_status,
            cycle=CycleIn.model_validate(cyc.slot_inputs), level=level,
        ))
    return WorksheetSaveIn(rows=out)


class _StoredRow(WiRowSaveIn):
    """已存在資料庫的列：次數上限是輸入的規則，舊資料超過時照樣讀得回來（重算、套用不因此失敗）。"""

    frequency: float = Field(default=1, gt=0)


class MixedRuleSets(Exception):
    """工時表各列的規則版本不一致。整份存檔會以第一列的版本重算全部列（既有行為），套用是伺服器端動作、
    使用者沒看到其他列被改版，所以先拒絕。"""


async def apply_suggestions(
    session: AsyncSession,
    worksheet_id: uuid.UUID,
    wi_row_ids: Sequence[uuid.UUID],
    *,
    base_revision: int,
    computed_at: datetime,
    actor: str,
) -> dict[str, Any]:
    """使用者確認後套用：重算一次、和存著的建議比對、寫進 cycle、該列距離狀態設 confirmed，走整份存檔。

    每一列的每一格都要是 `suggested` 才能套用（需 IE 裁決或算不出來的格位，請人工填並標 manual）。
    """
    from ddm_v2.services.v2.worksheet_service import save_worksheet

    ws, pv = await _worksheet_context(session, worksheet_id, lock=True)
    _require_draft(pv)
    wanted = list(dict.fromkeys(wi_row_ids))
    stored: dict[uuid.UUID, list[WiRowDistanceSuggestion]] = {}
    for s in (await session.execute(
        select(WiRowDistanceSuggestion).where(
            WiRowDistanceSuggestion.worksheet_id == worksheet_id, WiRowDistanceSuggestion.wi_row_id.in_(wanted)
        ).with_for_update()
    )).scalars():
        stored.setdefault(s.wi_row_id, []).append(s)
    marks = dict((await session.execute(
        select(WiRow.id, WiRow.distance_status).where(WiRow.worksheet_id == worksheet_id, WiRow.id.in_(wanted))
    )).all())
    blocked: dict[uuid.UUID, str] = {}
    for rid in wanted:
        items = stored.get(rid)
        if rid not in marks or not items:
            blocked[rid] = "no_suggestion"
        elif marks[rid] == "not_applicable":
            # 人標了「此動作無距離」，不讓套用把它蓋成 confirmed（要改請先改標示）
            blocked[rid] = "marked_not_applicable"
        elif any(s.status != "suggested" for s in items):
            blocked[rid] = next(s.reason or s.status for s in items if s.status != "suggested")
    if blocked:
        raise NotApplicable(blocked)
    # 使用者看到的那一次計算之後有人重新算過 → 不套用沒看過的值
    seen = {s.computed_at for items in stored.values() for s in items}
    if seen != {computed_at}:
        raise SuggestionChanged(wanted)
    fresh, _settings, _snap, _policy = await _compute(session, ws, pv)
    # 不需要距離的格（m3 非 ladder）沒有存：比對時也不算
    changed = [
        rid for rid in wanted
        if sorted(s.key() for s in fresh.get(rid, []) if s.status != NOT_NEEDED)
        != sorted(_stored_key(s) for s in stored[rid])
    ]
    if changed:
        raise SuggestionChanged(changed)
    payload = await save_payload_from_db(session, worksheet_id)
    codes = {r.cycle.rule_set_code for r in payload.rows}
    if len(codes) > 1:
        raise MixedRuleSets(sorted(c or "" for c in codes))
    ladder = await ladder_codes(session, [r.cycle.model_dump(mode="json") for r in payload.rows], ws)
    targets = set(wanted)
    rows = []
    for r in payload.rows:
        if r.id in targets:
            cycle = apply_to_cycle(r.cycle.model_dump(mode="json"), fresh[r.id], ladder)
            r = r.model_copy(update={"cycle": CycleIn.model_validate(cycle), "distance_status": "confirmed"})
        rows.append(r)
    out = await save_worksheet(
        session, worksheet_id, WorksheetSaveIn(rows=rows, base_revision=base_revision), edited_by=actor,
        record_stage="compute",
    )
    now = _now()
    for items in stored.values():
        for s in items:
            s.applied_by = actor
            s.applied_at = now
    await session.flush()
    return out
