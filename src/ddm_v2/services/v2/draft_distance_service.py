"""步驟 1 的「物件歸區」與「計算」子步驟（ADR-040 D1，V3）：在寫入工時表之前，對編輯區草稿做歸區清單與 A、B 計算。

- 物件清單（`draft_objects`）：未寫入草稿用到的物件（目標物、元件、從哪裡、到哪裡、工具）去重列出，附出現的草稿數、
  目前的歸區、是不是候選、要不要歸區（ADR-043 D1）。也數出完全沒有物件的草稿（例：目視確認）——它們沒有距離可算。
- 計算（`compute_draft_distances`）：只由 MOST 算，不呼叫 AI。
  - A：與步驟 2 相同的端點與規則（`distance_service.suggest_row`）：a0＝人→從哪裡（沒有時用目標物）、
    a3／m3＝從哪裡→到哪裡、a6＝到哪裡→人；≤ 門檻填 reach、> 門檻填 foot（a6 超過門檻、m3 超過 75 cm 標需 IE 裁決）。
  - B（ADR-040 D3）：以端點高度（區域或物件中心的 z）判斷。b1 看取物處（從哪裡，沒有時目標物），b4（GM）看放置處（到哪裡）。
    低於彎腰門檻 → 建議 `b_bend`；高於伸高門檻 → 需 IE 裁決（不改）；介於兩者之間且目前是 `b_bend` → 建議 `b_none`
    （高度不支持彎腰），其他代碼（例 `b_eye`）不動。算不出高度 → 不改。
  - 只算**待確認**（pending）的草稿；已確認的不動（使用者確認的是當時看到的值）。
  - 只覆蓋「系統給的」格位值：上次計算填的；沒算過時是解析當下的值（parse_snapshot.parsed_slots，AI 的估計不採用）；
    都沒紀錄（手填草稿）時是空值。其他＝人填的，保留並標 kept_manual。上次計算填、這次算不出來的 A 格清回空值，
    之後又算得出來就再填；清空後人標了距離狀態，那個 0 就算人認可的，不再自動填。
  - 距離狀態只在「沒有」或「上次由計算設的」時才改（人設的「此動作無距離」等不動）：A 全部由計算填入 → 已確認
    （人在審核子步驟確認草稿＝確認距離）；有人填的格位、其餘由計算填入 → 手動；有算不出來的格位 → 不標。
  - 解析不完整、而且還沒人補過的草稿：計算只填距離與 B，不算「人補過」（同步更新 parse_snapshot 的 cycle_hash），
    DRAFT_INCOMPLETE 的把關不受影響。
  - 每列 `parse_snapshot["distance"]` 記下計算時間、門檻、每格的建議與端點來源，審核畫面顯示依據。
TMU 一律由引擎在寫入時算（ADR-031 I1）；這裡只寫公分與 B 代碼。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.policy import ModelingPolicyVersion
from ddm_v2.models.v2.vocab import WorkVocabItem
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
from ddm_v2.services.v2 import distance_service as dist
from ddm_v2.services.v2 import layout_service as ls
from ddm_v2.services.v2 import row_records as rr
from ddm_v2.services.v2 import vocab_kinds as vk
from ddm_v2.services.v2.policy_service import distance_settings
from ddm_v2.services.v2.wi_draft_service import cycle_hash, is_unfilled_incomplete, slot_values
from ddm_v2.services.v2.worksheet_service import NotEditable, WorksheetNotFound

OPEN_STATUSES = ("pending", "confirmed")
# 計算規則的版本：規則改了（例：2026-12-21 m3 非 ladder 不需距離、CM 終點用目標物），已算過的草稿指紋跟著變，
# 判「計算過期」、確認時自動重算；不然舊結果會一直擋著。改計算規則時要遞增
COMPUTE_RULES_VERSION = "2026-12-21.1"
_ROLE_FIELDS = (("object", "object_vocab_id"), ("component", "component_vocab_id"), ("from", "from_vocab_id"),
                ("to", "to_vocab_id"), ("tool", "tool_vocab_id"))
_ROLE_ORDER = {"object": 0, "component": 1, "from": 2, "to": 3, "tool": 4}


def _uuid(v: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


async def _context(session: AsyncSession, worksheet_id: uuid.UUID, *, lock: bool = False):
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


async def _open_drafts(session: AsyncSession, worksheet_id: uuid.UUID, *, lock: bool = False) -> list[WiDraftRow]:
    stmt = (select(WiDraftRow).where(WiDraftRow.worksheet_id == worksheet_id, WiDraftRow.status.in_(OPEN_STATUSES))
            .order_by(WiDraftRow.sort_order, WiDraftRow.order_in_group, WiDraftRow.created_at, WiDraftRow.id))
    if lock:
        stmt = stmt.with_for_update()
    return list((await session.execute(stmt)).scalars())


# ── 物件歸區清單 ─────────────────────────────────────────────────────────────

async def draft_objects(session: AsyncSession, worksheet_id: uuid.UUID, *, include_drafts: bool = True) -> dict[str, Any]:
    """步驟 3 的物件清單（ADR-043 D1）：一個物件只出現一次，附它在這份工時表當過的角色（含元件）、類別與歸區。

    - `needs_zone`：這個物件要不要歸區。地點、工具：要；零件：只有當 GM 的目標物、而且沒寫從哪裡（去它放的地方拿）時才要，
      其他角色用治具區座標；手：不歸區（不列出）。
    - `zone_ok`：目前的歸區符合類別（零件只能拿料區、工具只能工具區）；False＝需重新歸區（例：v2_0063 搬移前歸在舊組裝區）。
    - 被合併掉的詞彙（`merged_into`）算在保留者身上。
    """
    _ws, pv = await _context(session, worksheet_id)
    if not include_drafts:  # 物件清單只來自草稿：無權者看到空的（不釘版、不讀區域）
        return {"worksheet_id": worksheet_id, "sku_id": pv.sku_id, "objects": [], "drafts_without_object": 0,
                "fixture_zone_ids": [], "default_fixture_zone_id": None}
    drafts = await _open_drafts(session, worksheet_id)
    layout_version_id = await ls.ensure_pinned(session, _ws, pv)
    loc = await dist.locator(session, layout_version_id, _ws)
    roles: dict[uuid.UUID, set[str]] = {}
    counts: dict[uuid.UUID, int] = {}
    picked_gm: set[uuid.UUID] = set()  # 當過 GM 目標物（要自己的拿料區）
    no_object = 0
    for d in drafts:
        c = d.content or {}
        seq = (c.get("cycle") or {}).get("seq") or "GM"
        seen: set[uuid.UUID] = set()
        for role, field in _ROLE_FIELDS:
            raw = _uuid(c.get(field))
            if raw is None:
                continue
            vid = loc.canonical(raw)
            roles.setdefault(vid, set()).add(role)
            seen.add(vid)
            if role == "object" and seq != "CM" and not c.get("from_vocab_id"):
                picked_gm.add(vid)  # 去它放的地方拿（沒寫從哪裡時起點是目標物）
        for vid in seen:
            counts[vid] = counts.get(vid, 0) + 1
        if not seen:
            no_object += 1
    items = {v.id: v for v in (await session.execute(
        select(WorkVocabItem).where(WorkVocabItem.id.in_(list(roles)))
    )).scalars()} if roles else {}
    out = []
    for vid, rs in roles.items():
        v = items.get(vid)
        if v is None or v.kind == vk.HAND:
            continue
        a = loc.assignments.get(vid)
        zone_id = a.zone_id if a is not None else None
        zone_type = loc.zone_types.get(zone_id) if zone_id else None
        out.append({
            "vocab_item_id": vid, "kind": v.kind, "name_zh": v.name_zh, "name_en": v.name_en,
            "roles": sorted(rs, key=_ROLE_ORDER.__getitem__), "draft_count": counts.get(vid, 0),
            "zone_id": zone_id, "candidate": v.status == "candidate",
            "needs_zone": v.kind != vk.PART or vid in picked_gm,
            "zone_ok": zone_type is None or vk.zone_allowed(v.kind, zone_type),
        })
    # 要人處理的排前面：要歸區卻沒歸、歸錯區
    out.sort(key=lambda o: (not ((o["needs_zone"] and o["zone_id"] is None) or not o["zone_ok"]), o["name_zh"].lower()))
    from ddm_v2.services.v2 import object_carry

    await object_carry.annotate(session, worksheet_id, pv.sku_id, out)  # 沿用上一版、相似提示（ADR-043 D5）
    fixtures = sorted((z for z in loc.zones.values() if loc.zone_types.get(z.id) == "fixture"),
                      key=lambda z: z.dsx_zone_code)
    return {"worksheet_id": worksheet_id, "sku_id": pv.sku_id, "objects": out, "drafts_without_object": no_object,
            "fixture_zone_ids": [z.id for z in fixtures], "default_fixture_zone_id": _ws.default_fixture_zone_id}


# ── 計算 A、B ────────────────────────────────────────────────────────────────

def suggest_b(slot: str, end: dist.Endpoint, current: str | None, *, bend_below: float, overhead_above: float
              ) -> dict[str, Any]:
    """一格 B 的建議。純函式。回傳 {slot, status, b_code, z_cm, reason}；status：suggested｜needs_ie｜unchanged｜unavailable。"""
    if end.point is None:
        return {"slot": slot, "status": "unavailable", "b_code": None, "z_cm": None, "reason": end.reason}
    z = round(end.point[2], 1)
    raw = end.point[2]
    if raw < bend_below:
        return {"slot": slot, "status": "suggested", "b_code": "b_bend", "z_cm": z, "reason": "below_bend"}
    if raw > overhead_above:
        return {"slot": slot, "status": "needs_ie", "b_code": None, "z_cm": z, "reason": "above_overhead"}
    if current == "b_bend":
        return {"slot": slot, "status": "suggested", "b_code": "b_none", "z_cm": z, "reason": "within_range"}
    return {"slot": slot, "status": "unchanged", "b_code": None, "z_cm": z, "reason": "within_range"}


def _as_float(v: Any) -> Any:
    """數字一律當浮點：系統寫 0、存檔讀回 0.0 是同一個值，不能因此變成「要重算」。"""
    if isinstance(v, dict):
        return {k: _as_float(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_as_float(x) for x in v]
    return float(v) if isinstance(v, int) and not isinstance(v, bool) else v


def compute_fingerprint(content: dict[str, Any], loc: dist.Locator, policy_id: uuid.UUID | None) -> str:
    """計算的輸入指紋：釘住的設置版本與作業員、位置詞彙與它們的歸區座標、政策版本、格位（ADR-041 §3.4 compute_stale 用）。"""
    # 釘住的設置版本與作業員都納入：改用另一版（即使座標剛好相同）也要重算（ADR-041 §3.4／§3.5 修訂）
    parts: dict[str, Any] = {"rules": COMPUTE_RULES_VERSION,
                             "policy": str(policy_id) if policy_id else None,
                             "layout_version": str(loc.layout_version_id) if loc.layout_version_id else None,
                             "operator": list(loc.operator) if loc.operator else None}
    # 每個端點的類別、出處與區域也納入（ADR-043 D2）：改物件類別、改預設治具時座標可能剛好不變，仍要重算
    seq = (content.get("cycle") or {}).get("seq") or "GM"
    for f, role in (("object_vocab_id", "object"), ("from_vocab_id", "from"), ("to_vocab_id", "to")):
        vid = _uuid(content.get(f))
        e = loc.endpoint(role, vid, seq) if vid else None
        parts[f] = [str(vid) if vid else None, list(e.point) if e and e.point else None,
                    loc.kind_of(vid), e.source if e else None, str(e.zone_id) if e and e.zone_id else None,
                    e.reason if e else None]
    parts["cycle"] = {k: v for k, v in (content.get("cycle") or {}).items() if k != "rule_set_code"}
    return hashlib.sha256(json.dumps(_as_float(parts), sort_keys=True, default=str).encode()).hexdigest()[:32]


def _is_empty(slot: str, v: Any) -> bool:
    if slot in ("b1", "b4"):
        return v in (None, "b_none")
    return all(not x for x in (v or []))


async def compute_draft_distances(
    session: AsyncSession, worksheet_id: uuid.UUID, *, actor: str, draft_ids: Sequence[uuid.UUID] | None = None,
) -> list[dict[str, Any]]:
    """算待確認草稿的 A、B 並填入。回傳每列結果：{draft_id, status, distance_status, slots, b}。"""
    ws, pv = await _context(session, worksheet_id, lock=True)  # 先鎖工時表（與寫入、確認同一把鎖）
    if pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可編輯")
    policy = await session.get(ModelingPolicyVersion, ws.modeling_policy_version_id) if ws.modeling_policy_version_id else None
    settings, _src = distance_settings(policy)
    threshold = float(settings["reach_foot_threshold_cm"])
    bend, overhead = float(settings["bend_below_cm"]), float(settings["overhead_above_cm"])
    loc = await dist.locator(session, await ls.ensure_pinned(session, ws, pv), ws)
    person = loc.person(settings)
    drafts = await _open_drafts(session, worksheet_id, lock=True)
    wanted = set(draft_ids) if draft_ids else None
    mkinds = await dist.m_verb_kinds(session, [(d.content or {}).get("cycle") or {} for d in drafts], ws)
    ladder = {c for c, k in mkinds.items() if k == "ladder"}
    now = datetime.now(timezone.utc)
    out: list[dict[str, Any]] = []
    for d in drafts:
        if wanted is not None and d.id not in wanted:
            continue
        if d.status != "pending":
            out.append({"draft_id": d.id, "status": "skipped_confirmed", "distance_status": None, "slots": [], "b": []})
            continue
        content = dict(d.content or {})
        cycle = dict(content.get("cycle") or {})
        seq = cycle.get("seq") or "GM"
        from_id, obj_id, to_id = (_uuid(content.get(k)) for k in ("from_vocab_id", "object_vocab_id", "to_vocab_id"))
        origin = loc.endpoint("from", from_id, seq) if from_id else loc.endpoint("object", obj_id, seq)
        destination = dist.cm_destination(loc, seq, to_id, obj_id)
        n_ladder, free, foot = dist.m_shape(cycle, mkinds)
        a_sugs = dist.suggest_row(seq, person=person, origin=origin, destination=destination, threshold_cm=threshold,
                                  ladder_components=n_ladder, m_distance_free=free, m_foot=foot)
        b_sugs = [suggest_b("b1", origin, (cycle.get("b1") or {}).get("b_code"), bend_below=bend, overhead_above=overhead)]
        if seq != "CM":
            b_sugs.append(suggest_b("b4", destination, (cycle.get("b4") or {}).get("b_code"),
                                    bend_below=bend, overhead_above=overhead))

        snap0 = d.parse_snapshot or {}
        prev_dist = snap0.get("distance") or {}
        prev = prev_dist.get("applied") or {}
        parsed = snap0.get("parsed_slots")
        cur_vals = slot_values(cycle)
        cur_status, set_by_compute = content.get("distance_status"), prev_dist.get("set_status")
        # 系統清成 0 之後人才標距離狀態（手動、無距離）：這個 0 是人認可的，狀態還在就不再自動填
        accepted: set[str] = set()
        if cur_status is not None:
            newly = prev_dist.get("cleared") or [] if cur_status != prev_dist.get("status") else []
            accepted = {slot for slot in [*(prev_dist.get("accepted") or []), *newly] if prev.get(slot) == cur_vals.get(slot)}

        def may_write(slot: str) -> bool:
            """格位現值還是「系統給的」才覆蓋：上次計算填的；沒算過時是解析當下的值；都沒紀錄時是空值。
            其他情況＝人填的，保留（不看 updated_by：改了敘述或手別不代表改了距離）。"""
            cur = cur_vals.get(slot)
            if slot in accepted:
                return False
            if slot in prev:
                return prev[slot] == cur
            if isinstance(parsed, dict) and slot in parsed:
                return parsed[slot] == cur
            return _is_empty(slot, cur)

        writable_a = [s for s in a_sugs if s.status == "suggested" and may_write(s.slot)]
        new_cycle = dist.apply_to_cycle(cycle, writable_a, ladder)
        for b in b_sugs:
            if b["status"] == "suggested" and may_write(b["slot"]):
                new_cycle[b["slot"]] = {**(new_cycle.get(b["slot"]) or {}), "b_code": b["b_code"]}
                b["applied"] = True
            else:
                b["applied"] = False
        # 上次由計算填入、這次算不出來（例：歸區被取消）的 A 格：清回空值，不留過期的距離。
        # 清空也是系統給的值，記進 applied：之後又算得出來才會再填
        cleared = []
        for s in a_sugs:
            if s.status != "suggested" and s.slot != "m3" and s.slot in prev and s.slot not in accepted \
                    and prev[s.slot] == cur_vals.get(s.slot):
                new_cycle[s.slot] = {**(new_cycle.get(s.slot) or {}), "reach_cm": 0, "foot_cm": 0}
                cleared.append(s.slot)
        new_vals = slot_values(new_cycle)
        applied = {slot: new_vals[slot] for slot in [*(s.slot for s in writable_a), *cleared]}
        applied.update({slot: prev[slot] for slot in accepted})
        applied.update({b["slot"]: new_vals[b["slot"]] for b in b_sugs if b["applied"]})
        # 人改過但不是上次計算值的格位：保留，標 kept_manual
        slots_json = []
        for s in a_sugs:
            # 人填的值：建議存在但人改過，或這格**沒有座標可算**、人自己填了（2026-12-21 驗收：編輯後才能確認）。
            # 算得出距離但超過門檻或上限的（a6_over_threshold、m_over_75，distance_cm 有值）不算：要人明確標距離狀態
            kept = ((s.status == "suggested" and s not in writable_a)
                    or (s.status in ("unavailable", "needs_ie") and s.distance_cm is None and not may_write(s.slot)
                        and not _is_empty(s.slot, cur_vals.get(s.slot))))
            slots_json.append({
                "slot": s.slot, "status": "kept_manual" if kept else s.status, "field": s.field,
                "distance_cm": s.distance_cm, "reason": s.reason,
                "start": s.start.as_json(), "end": s.end.as_json(),
            })
        was_unfilled = is_unfilled_incomplete(d)
        content["cycle"] = new_cycle
        statuses = [x["status"] for x in slots_json]
        # 人設的距離狀態（例：此動作無距離）不動；只改「沒有」或「上次由計算設的」
        set_status = set_by_compute
        if cur_status is None or cur_status == set_by_compute:
            if all(st in ("suggested", dist.NOT_NEEDED) for st in statuses):
                new_status = "confirmed"
            elif all(st in ("suggested", "kept_manual", dist.NOT_NEEDED) for st in statuses):
                new_status = "manual"  # 有人填的距離：照 ADR-038 D6 記成手動
            else:
                new_status = None  # 有算不出來的格位：不標（上次由計算標的也撤回）
            content["distance_status"] = new_status
            set_status = new_status
        d.content = content
        snap = dict(d.parse_snapshot or {})
        snap["distance"] = {
            "computed_at": now.isoformat(), "computed_by": actor, "threshold_cm": threshold,
            "person_offset_cm": [float(v) for v in settings["person_offset_cm"]],
            "person_cm": list(person.point or ()), "person_source": person.source, "bend_below_cm": bend, "overhead_above_cm": overhead,
            "modeling_policy_version_id": str(policy.id) if policy else None,
            "slots": slots_json, "b": b_sugs, "applied": applied, "set_status": set_status,
            "cleared": cleared, "accepted": sorted(accepted), "status": content.get("distance_status"),
        }
        if was_unfilled:
            # 系統填距離不算「人補過」：解析不完整的把關不受影響
            snap["cycle_hash"] = cycle_hash(new_cycle)
        d.parse_snapshot = snap
        d.updated_at = now
        # 計算本身完成就是 done；哪幾格算不出記在 detail，「距離缺」由讀取時的檢查判斷（ADR-041 §3.4）
        await rr.record(
            session, row_id=d.id, worksheet_id=worksheet_id, stage="compute", outcome="done",
            actor=rr.SYSTEM, fingerprint=compute_fingerprint(content, loc, policy.id if policy else None),
            detail={"by": actor, "slots": {x["slot"]: x["status"] for x in slots_json},
                    "b": {b["slot"]: b["status"] for b in b_sugs}, "distance_status": content.get("distance_status")},
        )
        out.append({"draft_id": d.id, "status": "computed",
                    "distance_status": content.get("distance_status"), "slots": slots_json, "b": b_sugs})
    await session.flush()
    return out
