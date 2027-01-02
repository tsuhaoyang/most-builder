"""worksheet 持久化服務：存/讀整份 WI（wi_row + most_cycle + level_entry）。

存的設計（data-model §1.5 / §2.9）：
- slot_inputs(JSONB) = 前端送的原始 CycleIn（權威真相）。
- total_tmu/total_seconds/seq_kind 升欄；computed/narrative 為可重生快取。
- rule_set_id 快照（可回放）。vocab 走 wi_row FK。
- 存採「整份取代」：刪舊 wi_rows（cascade 連帶 cycle/level）再以前端穩定 id 重建。
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ConflictError
from ddm_v2.models.v2.policy import LevelPolicyVersion, ModelingPolicyVersion
from ddm_v2.models.v2.rule_set import RuleSet
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.worksheet import LevelEntry, MostCycle, MostWorksheet, ProcessVersion, WiRow
from ddm_v2.most_engine import SequenceError, compute_cycle, load_rule_set_from_db
from ddm_v2.most_engine.narrative import HAND_NAMES, build_narrative
from ddm_v2.most_engine.narrative_en import build_narrative_en
from ddm_v2.most_engine.providers import build_label_map, load_options_from_db
from ddm_v2.most_engine.rule_set_data import TMU_TO_SEC
from ddm_v2.schemas.v2.most import CycleIn, cycle_in_to_engine, resolve_cycle_rule_set
from ddm_v2.schemas.v2.worksheet import WiRowSaveIn, WorksheetSaveIn
from ddm_v2.services.v2 import precedence_service as precedence
from ddm_v2.services.v2 import row_records as rr
from ddm_v2.services.v2.access_rules import can_access
from ddm_v2.services.v2.audit_service import log_audit
from ddm_v2.services.v2.level_validation_service import assert_publishable, validate_and_persist
from ddm_v2.services.v2.no_distance import ZERO_SLOTS, distances, zero_distances
from ddm_v2.services.v2.no_distance_history import KEY, MARKED, Cleared, latest_cleared, still_cleared
from ddm_v2.services.v2.outbox_service import enqueue_worksheet_saved
from ddm_v2.services.v2.policy_service import level_summary, modeling_summary
from ddm_v2.services.v2.row_checks import NO_DISTANCE, distance_unmarked_clause
from ddm_v2.services.v2.rule_set_service import get_active_rule_set_code
from ddm_v2.services.v2.worksheet_revision import (
    bump_worksheet_revision,
    content_hash_from_read,
    set_content_hash,
)

if TYPE_CHECKING:
    from ddm_v2.auth.deps import CurrentUser


class WorksheetNotFound(Exception):
    pass


class RuleSetNotFound(Exception):
    pass


class NotEditable(Exception):
    pass


class NotLatestOfLine(Exception):
    """核准的不是同 SKU＋同線別的最新版（守則 §1：只在最新版上流轉；BL-ENG-25）。"""

    def __init__(self, latest_worksheet_id: uuid.UUID | None, latest_version_no: str | None) -> None:
        super().__init__("只能核准該線別的最新版")
        self.latest_worksheet_id = latest_worksheet_id
        self.latest_version_no = latest_version_no


async def _assert_latest_of_line(session: AsyncSession, pv: ProcessVersion, ws: MostWorksheet) -> None:
    """同 SKU、同線別（coalesce(model_label, '')，與工時表清單聚合鍵一致）的最新版（created_at、id 由新到舊）。

    與 cases_service 的代表版、`_version_info` 的版本順序一致；created_at 相同時由 id 決勝。
    """
    line = func.coalesce(MostWorksheet.model_label, "")
    latest = (await session.execute(
        select(MostWorksheet.id, ProcessVersion.id, ProcessVersion.version_no)
        .join(ProcessVersion, ProcessVersion.id == MostWorksheet.process_version_id)
        .where(ProcessVersion.sku_id == pv.sku_id, line == (ws.model_label or ""))
        .order_by(ProcessVersion.created_at.desc(), ProcessVersion.id.desc())
        .limit(1)
    )).first()
    if latest is not None and latest[1] != pv.id:
        raise NotLatestOfLine(latest[0], latest[2])


class SimoPairInvalid(Exception):
    pass


class RowSequenceError(SequenceError):
    """`SequenceError` ＋ 出錯的列位置。

    30 列的表存檔失敗時，「[M_HAND_RANGE] 手度 181° 超出值表」指不出要改哪一列——
    同一個 service 的 `SimoPairInvalid` 早就有列出 row id，兩種錯誤不該有兩種待遇。
    **`code` 一字不改**（前端與測試以它為契約），只在 message 前面補列位置，
    另外把 `seq_no`／`row_id` 掛成屬性供 API 層放進 detail。
    """

    def __init__(self, exc: SequenceError, *, seq_no: Any, row_id: Any) -> None:
        raw = str(exc)
        prefix = f"[{exc.code}] "
        if raw.startswith(prefix):
            raw = raw[len(prefix):]      # 不要疊出 `[CODE] … [CODE] …`
        super().__init__(exc.code, f"第 {seq_no} 列：{raw}")
        self.seq_no = seq_no
        self.row_id = row_id


@dataclass
class ComputedRow:
    """一列的計算結果（純計算，不碰 DB 寫入）。save 與 preview 共用（ADR-035 D10 B3）。"""

    row_in: Any                 # WiRowSaveIn
    result: Any                 # compute_cycle 回傳（seq/letters/slot_tmus/total_tmu/total_seconds/tech_line）
    narrative_zh: str
    narrative_en: str
    cycle_json: dict[str, Any]
    simo_group_id: str | None   # 正規化後（SIMO 標記）


@dataclass
class ComputeContext:
    """compute_rows_for_save 的共用上下文（rule-set 快照等）。"""

    code: str
    rs_row: Any                 # RuleSet
    rsdata: Any                 # RuleSetData


async def compute_rows_for_save(
    session: AsyncSession, ws: MostWorksheet, payload: WorksheetSaveIn
) -> tuple[list[ComputedRow], ComputeContext]:
    """逐列計算（rule-set／vocab／引擎／敘述／SIMO 正規化）。**不 session.add／flush**；只讀。

    save_worksheet 與 lb_preview_report（dry-run）共用同一套計算，保證兩路徑逐位元一致。
    engine 例外 → RowSequenceError（與存檔相同）。
    """
    # ── 候選物件（ADR-040 D2）：已合併的候選改指正式詞彙；別的 SKU 的候選不能用 ──
    from ddm_v2.services.v2.vocab_candidate_service import remap_row_vocab

    await remap_row_vocab(session, ws, payload.rows)

    # ── rule-set 解析（同 save_worksheet）──
    code = (payload.rows[0].cycle.rule_set_code if payload.rows else None) or await get_active_rule_set_code(session)
    rs_row = (await session.execute(select(RuleSet).where(RuleSet.code == code))).scalar_one_or_none()
    if rs_row is None:
        raise RuleSetNotFound(code)
    rsdata = await load_rule_set_from_db(session, code)
    rsdata.validate_complete()
    opts = await load_options_from_db(session, code)
    labels = build_label_map(opts)

    # ── SIMO 正規化（同 save_worksheet）──
    row_ids = {r.id for r in payload.rows}
    parent: dict[Any, Any] = {}

    def _find(k):
        parent.setdefault(k, k)
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def _union(a, b):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    dependents: list[Any] = []
    pair_targets: set[Any] = set()
    for r in payload.rows:
        pid = getattr(r, "simo_with_row_id", None)
        if pid is None:
            continue
        if pid == r.id or pid not in row_ids:
            raise SimoPairInvalid(f"列 {r.id} 的 SIMO 配對無效：{pid}")
        dependents.append(r.id)
        pair_targets.add(pid)
        _union(r.id, pid)
    mutual = pair_targets & set(dependents)
    if mutual:
        raise SimoPairInvalid(
            f"SIMO 配對無效：列 {sorted(str(x) for x in mutual)} 被指為主列、卻又自身宣告配對（主列不得標記）")
    simo_group_of: dict[Any, str] = {}
    if dependents:
        roots: dict[Any, list] = {}
        for rid in dependents:
            roots.setdefault(_find(rid), []).append(rid)
        for n, (_root, members) in enumerate(sorted(roots.items(), key=lambda kv: str(kv[0])), start=1):
            gid = f"SIMO-{n}"
            for m in members:
                simo_group_of[m] = gid

    # ── vocab 名（同 save_worksheet）──
    vids = {vid for r in payload.rows
            for vid in (r.object_vocab_id, r.from_vocab_id, r.to_vocab_id, r.component_vocab_id) if vid}
    vname: dict[uuid.UUID, str] = {}
    vname_en: dict[uuid.UUID, str] = {}
    if vids:
        for v in (await session.execute(select(WorkVocabItem).where(WorkVocabItem.id.in_(vids)))).scalars().all():
            vname[v.id] = v.name_zh
            vname_en[v.id] = v.name_en or v.name_zh

    # ── 逐列計算 ──
    computed: list[ComputedRow] = []
    for r in payload.rows:
        resolve_cycle_rule_set(r.cycle, code)  # 就地寫入 rule_set_code（同 save）
        engine_cycle = cycle_in_to_engine(r.cycle)
        try:
            result = compute_cycle(engine_cycle, rsdata)
        except SequenceError as exc:
            raise RowSequenceError(exc, seq_no=r.seq_no, row_id=r.id) from exc
        # ADR-040 V2：有元件時，敘述裡的目標物寫成「目標物的元件」（英文 "component of the object"）
        obj_zh = vname.get(r.object_vocab_id, "")
        obj_en = vname_en.get(r.object_vocab_id, "")
        if r.component_vocab_id and vname.get(r.component_vocab_id):
            comp_zh, comp_en = vname[r.component_vocab_id], vname_en.get(r.component_vocab_id, "")
            obj_zh = f"{obj_zh}的{comp_zh}" if obj_zh else comp_zh
            # 英文名缺時 vname_en 已退回中文名；兩邊都有值才組句，否則用有值的那個
            obj_en = f"{comp_en} of the {obj_en}" if (obj_en and comp_en) else (obj_en or comp_en)
        voc = {"object": obj_zh,
               "from": vname.get(r.from_vocab_id, "") if r.from_vocab_id else "",
               "to": vname.get(r.to_vocab_id, "") if r.to_vocab_id else "",
               "hand": HAND_NAMES.get(r.hand or "", "")}
        voc_en = {"object": obj_en,
                  "from": vname_en.get(r.from_vocab_id, "") if r.from_vocab_id else "",
                  "to": vname_en.get(r.to_vocab_id, "") if r.to_vocab_id else "",
                  "hand": r.hand or ""}
        cycle_json = r.cycle.model_dump(mode="json")
        computed.append(ComputedRow(
            row_in=r, result=result,
            narrative_zh=build_narrative(cycle_json, labels, voc),
            narrative_en=build_narrative_en(cycle_json, labels, voc_en),
            cycle_json=cycle_json,
            simo_group_id=simo_group_of.get(r.id, r.simo_group_id),
        ))
    return computed, ComputeContext(code=code, rs_row=rs_row, rsdata=rsdata)


async def save_worksheet(
    session: AsyncSession,
    worksheet_id: uuid.UUID,
    payload: WorksheetSaveIn,
    *,
    edited_by: str | None = None,
    record_stage: rr.Stage = "human_edit",
) -> dict[str, Any]:
    """整份存檔。`record_stage`：內容改動記成哪個處理階段（使用者改＝human_edit；套用距離建議＝compute；ADR-041 §3）。"""
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    if pv is not None and pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可存（請另存新檔）")

    # R1：任何內容 mutation 前先 CAS revision（失敗則不刪 rows）。
    # bump 走 raw SQL，但它會把 `ws` 這一顆（且只有這一顆）同步回 DB 真值，
    # 所以下面直接沿用 `ws` 就是 bump 後的狀態，不需要再 get 一次。
    await bump_worksheet_revision(
        session,
        worksheet_id=worksheet_id,
        base_revision=payload.base_revision,
        edited_by=edited_by,
    )
    await assert_version_still_draft(session, ws.process_version_id)

    # 工序表級寬放%（data-model §2.5）：payload 有帶才更新（加法相容）；帶 null＝清除。
    if "allowance_percent" in payload.model_fields_set:
        ws.allowance_percent = payload.allowance_percent

    # 存檔前記下既有列的來源（ADR-038 W1：整份取代原本會把每一列都重寫成 manual，
    # 匯入列與 AI 寫入列一存檔就失去出處）。id 沿用的列保留原來源；新 id 才是 manual。
    prior = {
        row.id: row
        for row in (
            await session.execute(
                select(
                    WiRow.id, WiRow.provenance, WiRow.source_import_id,
                    WiRow.source_module_id, WiRow.source_module_version, WiRow.distance_status,
                    WiRow.object_vocab_id, WiRow.from_vocab_id, WiRow.to_vocab_id,
                    WiRow.source_text, WiRow.source_group_key, WiRow.source_row_no,
                ).where(WiRow.worksheet_id == worksheet_id)
            )
        ).all()
    }
    prior_cycles = {
        row.wi_row_id: row.slot_inputs
        for row in (
            await session.execute(
                select(MostCycle.wi_row_id, MostCycle.slot_inputs)
                .join(WiRow, WiRow.id == MostCycle.wi_row_id)
                .where(WiRow.worksheet_id == worksheet_id)
            )
        ).all()
    }

    # ADR-041 §3：存檔前後逐列比對，記處理紀錄（內容改動、工序關係改動、新增、刪除）
    before_views = await row_views(session, worksheet_id)
    # 標「此動作無距離」的列距離一律是 0（2027-01-02 裁決）：新標的、或標著又被編輯的列才清；沒動到的舊列不回填
    status_of = {r.id: _distance_status_for_save(r, prior.get(r.id), prior_cycles.get(r.id)) for r in payload.rows}
    old_cleared = await latest_cleared(session, worksheet_id, before_views.keys())
    saved = [_apply_mark(r, status_of[r.id], before_views.get(r.id), old_cleared.get(r.id)) for r in payload.rows]
    payload = payload.model_copy(update={"rows": [r for r, _c in saved]})

    # ── 逐列計算（rule-set／vocab／引擎／敘述／SIMO 正規化）：與 preview 共用（ADR-035 D10 B3）──
    computed, ctx = await compute_rows_for_save(session, ws, payload)
    rs_row = ctx.rs_row

    # 新列的 id 由前端產生：不能借用別張工時表的列 id（處理紀錄以列 id 為鍵）
    await rr.assert_row_ids_free(session, worksheet_id, [r.id for r in payload.rows if r.id not in before_views])

    # ADR-046：explicit 模式的前置線掛在 wi_rows 上，整份取代會連帶 CASCADE 刪掉；先取出，重建列後寫回。
    # group／atomic 以既有值為準（前端送的不採用），「排」欄位清空。
    explicit = ws.precedence_mode == precedence.MODE_EXPLICIT
    kept_edges = await precedence.load_edges(session, worksheet_id) if explicit else []
    if explicit:
        precedence.apply_explicit_level(payload.rows, await precedence.explicit_group_keys(session, worksheet_id))

    # 整份取代（cascade 連帶刪 cycle/level）
    await session.execute(delete(WiRow).where(WiRow.worksheet_id == worksheet_id))
    await session.flush()

    persist_computed_rows(
        session,
        worksheet_id=worksheet_id,
        computed=computed,
        rs_row=rs_row,
        origin_of=lambda r: _origin_from_prior(prior.get(r.id)),
        distance_status_of=lambda r: status_of[r.id],
    )
    await session.flush()
    if explicit:
        await precedence.restore_edges(session, worksheet_id, kept_edges, {r.id for r in payload.rows})
    await _record_save(session, worksheet_id, before_views, await row_views(session, worksheet_id),
                       actor=edited_by or "unknown", stage=record_stage,
                       old_cleared=old_cleared, cleared={r.id: c for r, c in saved})
    return await finalize_content_change(session, ws, edited_by=edited_by)


# ── 處理紀錄（ADR-041 §3）──
# 比對用的列內容：seq_no 不列入（插入一列會讓後面所有列的序號都變，不是那些列被改了）。
_CONTENT_COLS = ("sub_activity", "key_parts", "hand", "object_vocab_id", "from_vocab_id", "to_vocab_id",
                 "tool_vocab_id", "component_vocab_id", "frequency", "simo_group_id", "wi_group", "distance_status")
_LEVEL_COLS = ("coefficient", "ascription", "level", "countersignature", "parent_countersignature", "order_in_group",
               "number", "number_count", "machine_count", "manpower", "worker_cub", "offline", "segment",
               "station_pin", "is_general", "general_role", "merge_lock", "action_type", "machine_unattended")


async def row_views(session: AsyncSession, worksheet_id: uuid.UUID) -> dict[uuid.UUID, tuple[dict, dict]]:
    """每列 (內容, 工序關係) 的比對用字典。"""
    out: dict[uuid.UUID, tuple[dict, dict]] = {}
    rows = (await session.execute(
        select(WiRow, MostCycle, LevelEntry)
        .outerjoin(MostCycle, MostCycle.wi_row_id == WiRow.id)
        .outerjoin(LevelEntry, LevelEntry.wi_row_id == WiRow.id)
        .where(WiRow.worksheet_id == worksheet_id)
        .execution_options(populate_existing=True)
    )).all()
    for wr, cyc, lv in rows:
        content = {c: getattr(wr, c) for c in _CONTENT_COLS}
        for k, v in ((cyc.slot_inputs if cyc is not None else None) or {}).items():
            if k != "rule_set_code":
                content[f"cycle.{k}"] = v
        level = {c: getattr(lv, c) for c in _LEVEL_COLS} if lv is not None else {}
        out[wr.id] = (content, level)
    return out


async def _record_save(
    session: AsyncSession, worksheet_id: uuid.UUID, before: dict, after: dict, *, actor: str, stage: rr.Stage,
    old_cleared: dict[uuid.UUID, Cleared], cleared: dict[uuid.UUID, Cleared],
) -> None:
    for rid, (content, level) in after.items():
        old = before.get(rid)
        # 標「無距離」清掉的距離有變才記（含變成沒有），讀取時最近一筆就是現況
        note = {KEY: cleared[rid]} if cleared[rid] != old_cleared.get(rid, {}) else {}
        if old is None:
            await rr.record(session, row_id=rid, worksheet_id=worksheet_id, stage="input", outcome="done",
                            actor=actor, detail={"source": "worksheet", **note})
            continue
        changes = rr.diff(old[0], content)
        if changes or note:
            await rr.record(session, row_id=rid, worksheet_id=worksheet_id, stage=stage, outcome="done",
                            actor=actor, changes=changes, detail={"fields": sorted(changes), **note})
        lchanges = rr.diff(old[1], level)
        if lchanges:
            await rr.record(session, row_id=rid, worksheet_id=worksheet_id, stage="level", outcome="done",
                            actor=actor, changes=lchanges, detail={"fields": sorted(lchanges)})
    gone = [rid for rid in before if rid not in after]
    if gone:
        await rr.record_deleted(session, row_ids=gone, worksheet_id=worksheet_id, actor=actor,
                                detail={"where": "worksheet"})


@dataclass(frozen=True)
class RowOrigin:
    """一列的來源（`wi_rows.provenance` 與出處欄）。"""

    provenance: str = "manual"
    source_import_id: uuid.UUID | None = None
    source_module_id: uuid.UUID | None = None
    source_module_version: int | None = None
    # v2_0064：原話三欄。整份存檔沿用既有列的值（前端不能改）；新列為空
    source_text: str | None = None
    source_group_key: str | None = None
    source_row_no: int | None = None


def _origin_from_prior(prior: Any) -> RowOrigin:
    if prior is None:
        return RowOrigin()
    return RowOrigin(
        provenance=prior.provenance or "manual",
        source_import_id=prior.source_import_id,
        source_module_id=prior.source_module_id,
        source_module_version=prior.source_module_version,
        source_text=prior.source_text,
        source_group_key=prior.source_group_key,
        source_row_no=prior.source_row_no,
    )


def distance_inputs(cycle: dict[str, Any] | None, object_id: Any, from_id: Any, to_id: Any) -> tuple[Any, ...]:
    """一列和距離有關的輸入：GM／CM、物件／從哪裡／到哪裡、a0／a3／a6 的距離欄位、m3 各分量的動詞與距離。"""
    c = cycle or {}

    def a(slot: str) -> tuple[float, float]:
        s = c.get(slot) or {}
        return (float(s.get("reach_cm") or 0), float(s.get("foot_cm") or 0))

    m = tuple(
        (x.get("verb_code"), float(x.get("distance_cm") or 0))
        for x in ((c.get("m3") or {}).get("m_components") or [])
    )
    ids = tuple(str(v) if v is not None else None for v in (object_id, from_id, to_id))
    return (c.get("seq"), *ids, a("a0"), a("a3"), a("a6"), m)


def _distance_status_for_save(row_in: WiRowSaveIn, prior: Any, prior_cycle: dict[str, Any] | None) -> str | None:
    """整份存檔時的距離狀態（ADR-038 D6）：有帶就用帶的（含 null＝清除）；沒帶就保留同 id 既有列的值。

    現有前端還不認得這個欄位，整份存檔時不能把人標過的狀態洗掉。
    例外（W7b，W2 留待項）：`confirmed`（系統算出、人確認）的列，若 `distance_inputs` 有任何不同，
    那個確認已不對應現在的值，退回未標示（要重新算或改標 manual）。`manual`／`not_applicable` 是人自己的判斷，不動。
    呼叫端明確帶了 `distance_status` 就以帶的為準（由呼叫端負責）。
    """
    if "distance_status" in row_in.model_fields_set:
        return row_in.distance_status
    if prior is None:
        return None
    if prior.distance_status == "confirmed":
        before = distance_inputs(prior_cycle, prior.object_vocab_id, prior.from_vocab_id, prior.to_vocab_id)
        after = distance_inputs(
            row_in.cycle.model_dump(mode="json"), row_in.object_vocab_id, row_in.from_vocab_id, row_in.to_vocab_id
        )
        if before != after:
            return None
    return prior.distance_status


def _apply_mark(r: WiRowSaveIn, status: str | None, before: tuple[dict, dict] | None, old: Cleared | None) -> tuple[WiRowSaveIn, Cleared]:
    """「無距離」的列：把距離清成 0，並回傳清掉了哪些值（標著無距離或之後改手動的列才有）。

    清掉的值以畫面送來的為準；這裡自己清的記當時的值。沒送的舊用戶端：沒動到的列沿用上次的紀錄，動過的當成沒有紀錄。
    """
    if status not in MARKED:
        return r, {}
    touched = _touched(r, status, before)
    was: Cleared = {} if touched else dict(old or {})
    if KEY in r.model_fields_set:
        was = r.cleared_distance.model_dump(exclude_none=True) if r.cleared_distance else {}
    cycle = r.cycle.model_dump(mode="json")
    if status == NO_DISTANCE and touched and (zero := zero_distances(cycle)) != cycle:
        was |= {s: v for s in ZERO_SLOTS if any(v := distances(s, cycle.get(s)))}
        cycle = zero
        r = r.model_copy(update={"cycle": CycleIn.model_validate(zero)})
    return r, still_cleared(was, cycle)


def _touched(r: WiRowSaveIn, status: str | None, before: tuple[dict, dict] | None) -> bool:
    """這次存檔有沒有動到這一列的內容（整份存檔會帶全部的列；同動於與工序關係不算）。"""
    if before is None:
        return True

    def view(content: dict[str, Any], cycle: dict[str, Any]) -> dict[str, Any]:
        full = CycleIn.model_validate(cycle).model_dump(mode="json", exclude={"rule_set_code", "frequency", "simo_group_id"}) if cycle else {}
        return {**{k: content.get(k) or None for k in _CONTENT_COLS if k != "simo_group_id"}, "frequency": float(content["frequency"] or 1),
                **{f"cycle.{k}": v for k, v in full.items()}}

    old = before[0]
    return bool(rr.diff(view(old, {k.removeprefix("cycle."): v for k, v in old.items() if k.startswith("cycle.")}),
                        view({**{k: getattr(r, k, None) for k in _CONTENT_COLS}, "distance_status": status}, r.cycle.model_dump(mode="json"))))


def persist_computed_rows(
    session: AsyncSession,
    *,
    worksheet_id: uuid.UUID,
    computed: list[ComputedRow],
    rs_row: RuleSet,
    origin_of: Callable[[Any], RowOrigin],
    distance_status_of: Callable[[Any], str | None] = lambda r: r.distance_status,
) -> None:
    """把計算好的列寫成 wi_row＋most_cycle＋level_entry（只 add，不 flush）。

    整份存檔（`save_worksheet`）與編輯區寫入（`wi_draft_service.commit_drafts`，追加到表尾）共用，
    兩條路徑寫出的列逐欄一致。`origin_of(row_in) -> RowOrigin` 決定每列的來源。
    """
    now = datetime.now(timezone.utc)
    for cr in computed:
        r = cr.row_in
        result = cr.result
        origin: RowOrigin = origin_of(r)
        session.add(WiRow(
            id=r.id, worksheet_id=worksheet_id, seq_no=r.seq_no,
            sub_activity=r.sub_activity, key_parts=r.key_parts, hand=r.hand,
            object_vocab_id=r.object_vocab_id, from_vocab_id=r.from_vocab_id,
            to_vocab_id=r.to_vocab_id, tool_vocab_id=r.tool_vocab_id, component_vocab_id=r.component_vocab_id,
            frequency=r.frequency, simo_group_id=cr.simo_group_id,
            wi_group=r.wi_group, provenance=origin.provenance,
            distance_status=distance_status_of(r),
            source_import_id=origin.source_import_id,
            source_module_id=origin.source_module_id,
            source_module_version=origin.source_module_version,
            source_text=origin.source_text,
            source_group_key=origin.source_group_key,
            source_row_no=origin.source_row_no,
        ))
        session.add(MostCycle(
            id=uuid.uuid4(), wi_row_id=r.id, seq_kind=result.seq, rule_set_id=rs_row.id,
            slot_inputs=cr.cycle_json,  # 權威原始輸入
            computed={"breakdown": [{"letter": L, "tmu": t} for L, t in zip(result.letters, result.slot_tmus)],
                      "tech_line": result.tech_line},
            narrative_zh=cr.narrative_zh, narrative_en=cr.narrative_en,
            total_tmu=result.total_tmu, total_seconds=result.total_seconds, computed_at=now,
        ))
        lv = r.level
        session.add(LevelEntry(
            id=uuid.uuid4(), wi_row_id=r.id, worksheet_id=worksheet_id,
            raw_seconds=result.total_seconds, coefficient=lv.coefficient,
            ascription=lv.ascription, level=lv.level, countersignature=lv.countersignature,
            parent_countersignature=lv.parent_countersignature,
            order_in_group=lv.order, number=lv.number, number_count=lv.number_count,
            machine_count=lv.machine_count, manpower=lv.manpower,
            worker_cub=lv.worker_cub, offline=lv.offline, segment=lv.segment,
            station_pin=lv.station_pin, is_general=lv.is_general,
            general_role=lv.general_role, merge_lock=lv.merge_lock, action_type=lv.action_type,
            machine_unattended=lv.machine_unattended,
        ))


async def finalize_content_change(
    session: AsyncSession, ws: MostWorksheet, *, edited_by: str | None
) -> dict[str, Any]:
    """內容變更後的收尾（content hash、level validation、outbox），回傳讀取結果。存檔與編輯區寫入共用。"""
    worksheet_id = ws.id
    out = await read_worksheet(session, worksheet_id)
    ch = content_hash_from_read(out)
    await set_content_hash(session, worksheet_id=worksheet_id, content_hash=ch)
    await session.flush()
    out["content_hash"] = ch
    # R2b：save 後 append validation run（含 invalid）；不阻擋存檔
    if ws.level_policy_version_id is not None:
        await validate_and_persist(
            session, worksheet_id, trigger="save", actor=edited_by or "unknown"
        )
    # R3b：同交易寫 outbox（reference only）
    await enqueue_worksheet_saved(
        session,
        worksheet_id=worksheet_id,
        revision_no=int(ws.revision_no or 1),
        content_hash=ch,
        edited_by=edited_by,
    )
    return out


async def read_worksheet(session: AsyncSession, worksheet_id: uuid.UUID) -> dict[str, Any]:
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    wrs = (await session.execute(select(WiRow).where(WiRow.worksheet_id == worksheet_id).order_by(WiRow.seq_no))).scalars().all()
    rows: list[dict[str, Any]] = []
    total = 0.0
    explicit = ws.precedence_mode == precedence.MODE_EXPLICIT
    edges = [{"wi_row_id": str(a), "pred_wi_row_id": str(b)}
             for a, b in sorted(await precedence.load_edges(session, worksheet_id), key=lambda p: (str(p[0]), str(p[1])))
             ] if explicit else []
    for wr in wrs:
        cyc = (await session.execute(select(MostCycle).where(MostCycle.wi_row_id == wr.id))).scalar_one_or_none()
        lv = (await session.execute(select(LevelEntry).where(LevelEntry.wi_row_id == wr.id))).scalar_one_or_none()
        eff = float(cyc.total_tmu or 0) * float(wr.frequency or 1) if cyc else 0.0
        if not wr.simo_group_id:  # ADR-020：SIMO 標記列貢獻 0（時間由未標記主列吸收）
            total += eff
        rows.append({
            "wi_row_id": str(wr.id), "seq_no": wr.seq_no, "hand": wr.hand,
            "sub_activity": wr.sub_activity, "key_parts": wr.key_parts,
            "object_vocab_id": str(wr.object_vocab_id) if wr.object_vocab_id else None,
            "from_vocab_id": str(wr.from_vocab_id) if wr.from_vocab_id else None,
            "to_vocab_id": str(wr.to_vocab_id) if wr.to_vocab_id else None,
            "tool_vocab_id": str(wr.tool_vocab_id) if wr.tool_vocab_id else None,
            "component_vocab_id": str(wr.component_vocab_id) if wr.component_vocab_id else None,
            "frequency": float(wr.frequency),
            "simo_group_id": wr.simo_group_id,
            "wi_group": wr.wi_group,
            "distance_status": wr.distance_status,  # ADR-038 D6
            # v2_0064：原話（顯示用，不計入 content_hash）
            "source_text": wr.source_text, "source_group_key": wr.source_group_key, "source_row_no": wr.source_row_no,
            # F-03b §2 provenance（軟參考，非 FK）
            "source_module_id": str(wr.source_module_id) if wr.source_module_id else None,
            "source_module_version": wr.source_module_version,
            "cycle": {"seq_kind": cyc.seq_kind, "total_tmu": float(cyc.total_tmu), "total_seconds": float(cyc.total_seconds),
                      "tech_line": (cyc.computed or {}).get("tech_line"), "narrative": cyc.narrative_zh,
                      # 回應語言中立（ADR-032 D3.3）：兩語並列，由前端依 locale 挑欄
                      "narrative_en": cyc.narrative_en,
                      # LB 投影需 per-slot tmu（ADR-035 WP1/WP2 加法擴充）：由 computed.breakdown 帶出
                      "breakdown": (cyc.computed or {}).get("breakdown"),
                      "rule_set_id": str(cyc.rule_set_id), "slot_inputs": cyc.slot_inputs} if cyc else None,
            "level": {"second": float(lv.second), "coefficient": float(lv.coefficient),
                      "ascription": lv.ascription, "level": lv.level, "countersignature": lv.countersignature,
                      "parent_countersignature": lv.parent_countersignature,
                      "order": lv.order_in_group, "number": lv.number, "number_count": lv.number_count,
                      "machine_count": lv.machine_count, "manpower": lv.manpower} if lv else None,
            # LB 標記層（ADR-035 D7）：加法擴充；adapter（WP2）讀此鍵構 ProjectionTags
            "lb_tags": {"worker_cub": lv.worker_cub, "offline": lv.offline, "segment": lv.segment,
                        "station_pin": lv.station_pin, "is_general": lv.is_general,
                        "general_role": lv.general_role, "merge_lock": lv.merge_lock,
                        "action_type": lv.action_type, "machine_unattended": lv.machine_unattended} if lv else None,
        })
    cleared = await latest_cleared(session, worksheet_id, [wr.id for wr in wrs if wr.distance_status in MARKED])
    for r in rows:  # 標「無距離」清掉的距離：給人看「原本多少」、改回未標示時放回；不計入 content_hash
        r[KEY] = cleared.get(uuid.UUID(r["wi_row_id"])) or None
    total = round(total, 3)
    normal_seconds = round(total * TMU_TO_SEC, 4)
    allowance = float(ws.allowance_percent) if ws.allowance_percent is not None else None
    standard_seconds = round(normal_seconds * (1 + allowance / 100), 4) if allowance is not None else None
    # ADR-023 §3.4-4：帶 default_rule_set 現況狀態供警示徽章（純顯示，不進計算路徑）。
    # 單筆 lookup（非每列）→ 不構成 N+1；default_rule_set_id 可為 NULL → 回 None。
    default_rule_set: dict[str, Any] | None = None
    if ws.default_rule_set_id is not None:
        drs = await session.get(RuleSet, ws.default_rule_set_id)
        if drs is not None:
            default_rule_set = {"code": drs.code, "status": drs.status, "is_active": drs.is_active}
    modeling_policy = None
    if ws.modeling_policy_version_id is not None:
        mp = await session.get(ModelingPolicyVersion, ws.modeling_policy_version_id)
        modeling_policy = modeling_summary(mp)
    level_policy = None
    if ws.level_policy_version_id is not None:
        lp = await session.get(LevelPolicyVersion, ws.level_policy_version_id)
        level_policy = level_summary(lp)
    return {"worksheet_id": worksheet_id, "status": ws.status, "rows": rows, "total_tmu": total,
            # ADR-046：工序關係來源與（explicit 時的）前置線；進 content_hash 與 LB 投影，不在 WorksheetReadOut 對外
            "precedence_mode": ws.precedence_mode, "precedence_edges": edges,
            "normal_seconds": normal_seconds, "allowance_percent": allowance, "standard_seconds": standard_seconds,
            "default_rule_set": default_rule_set,
            "modeling_policy": modeling_policy,
            "level_policy": level_policy,
            "revision_no": int(ws.revision_no or 1),
            "content_hash": ws.content_hash,
            "distance_check_required": bool(ws.distance_check_required),
            "last_edited_by": ws.last_edited_by,
            "last_edited_at": ws.last_edited_at.isoformat() if ws.last_edited_at else None}


async def _version_info(
    session: AsyncSession, worksheet_id: uuid.UUID, *, viewer: CurrentUser | None
) -> dict[str, Any]:
    """內部：`viewer=None` 明確代表不過濾（核准／退役等 approver 以上的動作）。對外一律走 `list_versions`／`_version_info_unfiltered`。"""
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    # 同 SKU 的所有版本 + 各自的 worksheet id
    # id 當次要排序：同一時間建立的版本順序也固定（前端以最後一筆判斷是否該線別最新版）
    pvs = (await session.execute(select(ProcessVersion).where(ProcessVersion.sku_id == pv.sku_id)
                                 .order_by(ProcessVersion.created_at, ProcessVersion.id))).scalars().all()
    siblings = []
    for v in pvs:
        # ADR-047 5b：同 SKU 別人的草稿不在版本清單裡露出（呼叫者自己這份一定留）
        if viewer is not None and v.id != pv.id and not can_access(viewer, v.status, v.owner_employee_no):
            continue
        w = (await session.execute(select(MostWorksheet).where(MostWorksheet.process_version_id == v.id))).scalar_one_or_none()
        # ADR-039 U4（加法）：工時表頁步驟 4 要知道這一版的 process_version（簽核歷程）與線別（判斷是否該線別最新版）
        siblings.append({"version_no": v.version_no, "status": v.status,
                         "worksheet_id": str(w.id) if w else None, "is_current": v.id == pv.id,
                         "process_version_id": str(v.id), "model_label": w.model_label if w else None})
    return {"worksheet_id": str(worksheet_id), "version_no": pv.version_no, "status": pv.status,
            "sku_id": str(pv.sku_id), "versions": siblings,
            "process_version_id": str(pv.id), "model_label": ws.model_label}


MAX_MISSING_ROWS_REPORTED = 200


async def _reload_process_version(session: AsyncSession, pv_id: uuid.UUID) -> ProcessVersion:
    return (
        await session.execute(
            select(ProcessVersion).where(ProcessVersion.id == pv_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def assert_version_still_draft(session: AsyncSession, pv_id: uuid.UUID) -> None:
    """拿到工時表列鎖之後再確認一次版本仍是 draft。

    進入時的檢查在鎖之前；若剛好有核准在進行，鎖釋放時版本可能已是 approved，不能再寫進去。
    """
    pv = await _reload_process_version(session, pv_id)
    if pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可存（請另存新檔）")


async def assert_distance_complete(session: AsyncSession, ws: MostWorksheet) -> None:
    """距離完成檢查（ADR-038 D6）：開啟檢查的工時表，每一列都要有距離狀態才能核准。

    以明確狀態判斷，不看距離數值（A0 是合法值）。未開啟的工時表（既有資料）不檢查。
    GM 缺「到哪裡」又標「此動作無距離」不算標過（ADR-049 D5／T4；與編輯區的 `distance_missing` 同一判斷）。
    """
    if not ws.distance_check_required:
        return
    cond = (WiRow.worksheet_id == ws.id, distance_unmarked_clause())
    missing_count = (await session.execute(select(func.count()).select_from(WiRow).where(*cond))).scalar_one()
    if missing_count:
        # 只列前 MAX_MISSING_ROWS_REPORTED 列避免超大回應；總數看 missing_count
        rows = (
            await session.execute(
                select(WiRow.id, WiRow.seq_no).where(*cond).order_by(WiRow.seq_no).limit(MAX_MISSING_ROWS_REPORTED)
            )
        ).all()
        raise ConflictError(
            f"有 {missing_count} 列尚未標示距離狀態，無法核准",
            detail={
                "code": ErrorCode.DISTANCE_STATUS_MISSING,
                "missing_count": missing_count,
                "rows": [{"wi_row_id": str(r.id), "seq_no": r.seq_no} for r in rows],
            },
        )


async def assert_distance_current(session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion) -> None:
    """物件的區域搬動後，已寫入的列還是舊距離 → 不能核准（2027-01-02 裁決 1(a)）。哪些列算，見 `distance_service.outdated_rows`。"""
    from ddm_v2.services.v2.distance_service import outdated_rows

    stale = await outdated_rows(session, ws, pv)
    if not stale:
        return
    rows = (await session.execute(select(WiRow.id, WiRow.seq_no).where(WiRow.id.in_(stale)).order_by(WiRow.seq_no)
                                  .limit(MAX_MISSING_ROWS_REPORTED))).all()
    detail: dict[str, Any] = {
        "code": ErrorCode.DISTANCE_OUTDATED,
        "outdated_count": len(stale),
        "rows": [{"wi_row_id": str(r.id), "seq_no": r.seq_no} for r in rows],
    }
    raise ConflictError(f"有 {len(stale)} 列的距離和目前的區域對不上，要重新計算，無法核准", detail=detail)


async def publish_worksheet(session: AsyncSession, worksheet_id: uuid.UUID, actor: str | None = None) -> dict[str, Any]:
    # 先鎖工時表列再做任何檢查（ADR-038 W2）：存檔與編輯區寫入都經 bump_worksheet_revision 鎖同一列，
    # 鎖住後核准與它們依序執行，下面的檢查看到的是已提交的最新列，不會被並行存檔繞過。
    ws = (
        await session.execute(
            select(MostWorksheet)
            .where(MostWorksheet.id == worksheet_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    pv = await _reload_process_version(session, ws.process_version_id)
    if pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，無法核准")
    await _assert_latest_of_line(session, pv, ws)
    # R2b §9.5：publish 前查現有 valid run；不得在此新建證據
    await assert_publishable(session, worksheet_id)
    await assert_distance_complete(session, ws)
    await assert_distance_current(session, ws, pv)
    # ADR-040 D2：核准時把這一版用到的候選物件升格成正式主數據（同名正式詞彙已存在就改指過去）
    from ddm_v2.services.v2.vocab_candidate_service import promote_for_worksheet

    vocab_stats = await promote_for_worksheet(session, ws.id, actor=actor or "unknown")
    pv.status = "approved"
    pv.published_at = datetime.now(timezone.utc)
    pv.published_by = actor
    ws.status = "approved"
    await log_audit(
        session,
        entity_type="process_version",
        entity_id=pv.id,
        action="approve",
        from_status="draft",
        to_status="approved",
        actor=actor or "unknown",
        payload={"candidate_vocab": vocab_stats} if any(vocab_stats.values()) else None,
    )
    row_ids = (await session.execute(select(WiRow.id).where(WiRow.worksheet_id == ws.id))).scalars().all()
    await rr.record_many(session, [(rid, ws.id) for rid in row_ids], stage="approve", outcome="done",
                         actor=actor or "unknown", detail={"process_version_id": str(pv.id)})
    await session.flush()
    return await _version_info_unfiltered(session, worksheet_id)


async def clone_worksheet(session: AsyncSession, worksheet_id: uuid.UUID, actor: str | None = None,
                          layout_mode: str = "carry") -> dict[str, Any]:
    """另存新檔：深拷貝 version+worksheet+rows+cycles+level → 新 draft 版本。

    `layout_mode`（ADR-047 D3）：`carry` 把來源釘的設置複製成新版自己的一份（來源沒有設置時等同 fresh）；
    `fresh` 不帶設置、歸區、預設治具，並清掉自動算出（confirmed）的距離狀態，保留人填的（manual、not_applicable）。
    """
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    from ddm_v2.services.v2.process_version_service import next_version_no

    version_no = await next_version_no(session, pv.sku_id)

    new_pv = ProcessVersion(id=uuid.uuid4(), sku_id=pv.sku_id, version_no=version_no,
                            status="draft", source_version_id=pv.id, created_by=actor,
                            owner_employee_no=actor)  # ADR-047 D4：另存的人是新版的擁有者
    new_ws = MostWorksheet(id=uuid.uuid4(), process_version_id=new_pv.id, model_label=ws.model_label,
                           analyst=ws.analyst, study_date=ws.study_date, default_rule_set_id=ws.default_rule_set_id,
                           modeling_policy_version_id=ws.modeling_policy_version_id,
                           level_policy_version_id=ws.level_policy_version_id,
                           allowance_percent=ws.allowance_percent, status="draft",
                           revision_no=1, content_hash=None,
                           distance_check_required=ws.distance_check_required,
                           precedence_mode=ws.precedence_mode,  # 畫面位置在下面換成新列 id 後補上
                           layout_version_id=None, default_fixture_zone_id=None,  # carry 時在下面釘到自己的複本
                           last_edited_by=actor, last_edited_at=datetime.now(timezone.utc))
    session.add(new_pv)
    session.add(new_ws)
    await session.flush()
    carry = layout_mode == "carry" and ws.layout_version_id is not None
    if carry:  # 新版自己的一份設置（與版本同交易）；預設治具依區域編號帶過去（ADR-043 D2）
        from ddm_v2.services.v2 import layout_service as layout

        new_ws.layout_version_id, new_ws.default_fixture_zone_id = await layout.copy_version_for_clone(
            session, ws.layout_version_id, new_pv.id, ws.default_fixture_zone_id)
        await session.flush()

    wrs = (await session.execute(select(WiRow).where(WiRow.worksheet_id == worksheet_id).order_by(WiRow.seq_no))).scalars().all()
    # 來源版本指到的詞彙之後被合併或改類別另建（ADR-043）：新草稿改指保留者，格位放不下保留者的類別時沿用原值
    from ddm_v2.services.v2 import vocab_candidate_service as cand
    from ddm_v2.services.v2 import vocab_kinds as vk

    used = {getattr(wr, f) for wr in wrs for f in vk.ROW_FIELDS if getattr(wr, f) is not None}
    merged = await cand.merged_targets(session, used) if used else {}
    keeper_kind = dict((await session.execute(
        select(WorkVocabItem.id, WorkVocabItem.kind).where(WorkVocabItem.id.in_(set(merged.values())))
    )).all()) if merged else {}

    def _vid(f: str, v: uuid.UUID | None) -> uuid.UUID | None:
        t = merged.get(v) if v is not None else None
        return t if t is not None and vk.allowed(f, keeper_kind.get(t, "")) else v

    new_id_of: dict[uuid.UUID, uuid.UUID] = {}
    cleared = await latest_cleared(session, worksheet_id, [wr.id for wr in wrs if wr.distance_status in MARKED])
    for wr in wrs:
        new_row_id = uuid.uuid4()
        new_id_of[wr.id] = new_row_id
        await rr.record(session, row_id=new_row_id, worksheet_id=new_ws.id, stage="input", outcome="done",
                        actor=actor or "unknown", ref_id=wr.id, detail={"source": "clone", "from_worksheet": str(ws.id), **({KEY: c} if (c := cleared.get(wr.id)) else {})})
        session.add(WiRow(id=new_row_id, worksheet_id=new_ws.id, seq_no=wr.seq_no,
                          sub_activity=wr.sub_activity, key_parts=wr.key_parts, hand=wr.hand,
                          object_vocab_id=_vid("object_vocab_id", wr.object_vocab_id),
                          from_vocab_id=_vid("from_vocab_id", wr.from_vocab_id),
                          to_vocab_id=_vid("to_vocab_id", wr.to_vocab_id),
                          tool_vocab_id=_vid("tool_vocab_id", wr.tool_vocab_id),
                          component_vocab_id=_vid("component_vocab_id", wr.component_vocab_id),
                          frequency=wr.frequency, simo_group_id=wr.simo_group_id,
                          wi_group=wr.wi_group,
                          # fresh：距離依據沒了，系統算出並確認的（confirmed）回到未算；人填的保留（ADR-047 Q8）
                          distance_status=None if (not carry and wr.distance_status == "confirmed") else wr.distance_status,
                          provenance=wr.provenance, source_row_id=wr.id,
                          source_text=wr.source_text, source_group_key=wr.source_group_key,
                          source_row_no=wr.source_row_no))
        cyc = (await session.execute(select(MostCycle).where(MostCycle.wi_row_id == wr.id))).scalar_one_or_none()
        if cyc:
            session.add(MostCycle(id=uuid.uuid4(), wi_row_id=new_row_id, seq_kind=cyc.seq_kind,
                                  rule_set_id=cyc.rule_set_id, slot_inputs=cyc.slot_inputs, computed=cyc.computed,
                                  narrative_zh=cyc.narrative_zh, narrative_en=cyc.narrative_en,
                                  total_tmu=cyc.total_tmu,
                                  total_seconds=cyc.total_seconds, computed_at=cyc.computed_at))
        lv = (await session.execute(select(LevelEntry).where(LevelEntry.wi_row_id == wr.id))).scalar_one_or_none()
        if lv:
            session.add(LevelEntry(id=uuid.uuid4(), wi_row_id=new_row_id, worksheet_id=new_ws.id,
                                   raw_seconds=lv.raw_seconds, coefficient=lv.coefficient, ascription=lv.ascription,
                                   level=lv.level, countersignature=lv.countersignature,
                                   parent_countersignature=lv.parent_countersignature, order_in_group=lv.order_in_group,
                                   number=lv.number, number_count=lv.number_count,
                                   machine_count=lv.machine_count, manpower=lv.manpower,
                                   worker_cub=lv.worker_cub, offline=lv.offline, segment=lv.segment,
                                   station_pin=lv.station_pin, is_general=lv.is_general,
                                   general_role=lv.general_role, merge_lock=lv.merge_lock,
                                   action_type=lv.action_type, machine_unattended=lv.machine_unattended))
    await session.flush()
    await precedence.copy_to_clone(session, ws, new_ws, new_id_of)
    # clone 內容 hash 在首次讀取／儲存前可為空；採源內容再算一次供診斷
    out_src = await read_worksheet(session, new_ws.id)
    ch = content_hash_from_read(out_src)
    await set_content_hash(session, worksheet_id=new_ws.id, content_hash=ch)
    await session.flush()
    # R2b：clone 後對 revision=1 建立 validation 證據，使後續 publish 可過 gate
    if new_ws.level_policy_version_id is not None:
        await validate_and_persist(
            session, new_ws.id, trigger="revalidate", actor=actor or "unknown"
        )
    return {
        "new_worksheet_id": str(new_ws.id),
        "version_no": new_pv.version_no,
        "status": "draft",
        "source_version_no": pv.version_no,
        "revision_no": 1,
        "content_hash": ch,
        "layout_mode": "carry" if carry else "fresh",  # 實際結果：來源沒有設置時 carry 會是 fresh
    }


async def _version_info_unfiltered(session: AsyncSession, worksheet_id: uuid.UUID) -> dict[str, Any]:
    """不過濾同 SKU 他人草稿：只給 approver／admin 才能呼叫的動作（核准、退役）回傳用。"""
    return await _version_info(session, worksheet_id, viewer=None)


async def list_versions(session: AsyncSession, worksheet_id: uuid.UUID, *, viewer: CurrentUser) -> dict[str, Any]:
    return await _version_info(session, worksheet_id, viewer=viewer)


async def retire_worksheet(session: AsyncSession, worksheet_id: uuid.UUID, actor: str | None = None) -> dict[str, Any]:
    """將已核准的工序表退役（admin 專屬）。"""
    ws = await session.get(MostWorksheet, worksheet_id)
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    pv = await session.get(ProcessVersion, ws.process_version_id)
    if pv is None:
        raise WorksheetNotFound(str(worksheet_id))
    if pv.status != "approved":
        raise NotEditable("not_approved")
    # 退役不限最新版：核准新版不會自動退役舊的已核准版，舊版必須還能退役（BL-ENG-25 審查）
    pv.status = "retired"
    ws.status = "retired"
    await log_audit(
        session,
        entity_type="process_version",
        entity_id=pv.id,
        action="retire",
        from_status="approved",
        to_status="retired",
        actor=actor or "unknown",
    )
    await session.flush()
    return await _version_info_unfiltered(session, worksheet_id)
