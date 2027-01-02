"""每列的檢查（ADR-041 §3.4、§3.6）：讀取時由後端算，不存。

每條規則是一個 Specification（獨立類別）：看一列（`RowView`）與工時表的情境（`CheckContext`），回傳問題或 None。
問題帶代碼、嚴重度與要在抽屜裡打開的欄位（`field`）。

| 代碼 | 嚴重度 | 條件 |
|---|---|---|
| `object_not_zoned` | block | 列上的目標物／從哪裡／到哪裡在釘住的設置版本沒有歸區，且距離狀態不是「此動作無距離」。只看**要自己歸區**的物件（ADR-043 D1）：地點、工具都要；零件只在當 GM 目標物時要（其他角色用治具區）；手不歸區 |
| `parse_incomplete` | block | 草稿解析不完整，且格位沒被人補過（取代 DRAFT_INCOMPLETE 成為使用者看到的擋下） |
| `ai_unknown_code` | block | AI 回了 MOST 不認得的代碼（已丟掉），且這列還沒有人處理過：改過距離狀態以外的內容，或按過「已核對」（nlp-compiler：無人確認的採用要排除這類列） |
| `distance_missing` | block | 沒有未歸區的物件、計算也沒過期，但距離狀態為空（算不出或沒算；要人標「手動」或「此動作無距離」）。GM 沒有「到哪裡」時 `field=to_vocab_id`（畫面顯示「待補：到哪裡」，ADR-043 D4）。**GM 缺「到哪裡」又標「此動作無距離」不算標過**（ADR-049 D5／T4：無距離＝真實 A0，手不移動）：同樣回 `field=to_vocab_id`、`reason=to_missing`；CM 原地動作與已有目的地的 GM 照舊可標。草稿存檔不擋，確認寫入與核准才擋（核准 gate 與清單待辦數共用 `no_distance_invalid`／`distance_unmarked_clause`） |
| `ai_semantic_mismatch` | hint | AI 選的 code 與原句語意不符（規則表 `ai_integration/semantic_guard.py`，初始只有 `m_teartape`）；只提示、不擋確認；人改過就不再顯示（ADR-049 D6） |
| `ai_possible_duplicate` | hint | 同一句相鄰兩個 motion 內容完全相同；只提示、不刪、不擋確認；人改過就不再顯示（ADR-049 D6） |
| `repeat_suggestion` | hint | 句子寫「用工具鎖 N 顆」且拆解有一個動作選了「鎖附」（X 格）：建議把那一格重複 N 次（`detail={n, slot, evidence}`）。只提示，採用要人按；人動過次數或那一格的重複、改選別的動作，或按「略過」就不再顯示（ADR-049 A3／A4、2027-01-01 追記） |
| `object_count` | hint | 句子寫了數量（「一次拿 N 個」「鎖 N 顆」），而這一列目前的次數可能少算（`detail={n, advice, reason, screw_fix, frequency, repeat, evidence[], rows?, total?}`；`rows`／`total`＝同一組〔同物件、同動作、同一個從哪裡／到哪裡〕有幾列、次數合計，只有一列時沒有。判斷在 `object_count_plan`）。看目前內容，不看快照：採用或修改後還沒處理的列會接著提醒，次數對了、人改過次數或按「略過」就消失（ADR-049 2026-12-31、2027-01-01 追記） |
| `pick_missing` | hint | 句子寫「一次拿 N 個 X」，這一句卻沒有拿 X 的列（AI 漏拆）：請人新增並做 N 次（`detail={n, name, evidence}`）。一句只掛一列；這一句任何一列按「略過」才消失，改次數不會 |
| `multi_pickup` | hint | G 格選了「拿取(收集)」（`g_pick_collect`，一次拿多個），標準 WI 一次只能拿一個。看目前內容，不看來源：手動新增、人改過的草稿也提示；改選別的動作或按「略過」就不再顯示（ADR-049 2026-12-31 追記） |
| `hand_missing` | hint | 草稿沒有手別，句子也沒寫到手：看得出來、可以補，不算待處理，照樣可以確認（ADR-037 D3、2027-01-02 追記） |
| `hand_unclear` | hint | 草稿沒有手別，而句子有寫到手但對不出這一列是哪一隻：請人填；填了或按「略過」就不再顯示 |
| `hand_differs` | hint | 人選的（或 Excel 的）手別和句子寫的不同：照選的用，只提醒；改成一樣、人改過內容或按「略過」就不再顯示 |
| `name_fragment` | hint | AI 把名稱切壞（「子鎖」），那一格留空、沒建候選物件；那一格填了或按「略過」就不再顯示 |
| `compute_stale` | auto | 待確認草稿有位置但沒算過，或上次計算的輸入指紋 ≠ 現在（確認時系統自動重算） |

已寫入的工時表列：`object_not_zoned`、`distance_missing` 只在 `distance_check_required`（經新工作區寫入過）時檢查，
與核准檢查同一條件；`parse_incomplete`、`ai_unknown_code`、`compute_stale` 只看草稿
（工時表列沒有解析快照與計算紀錄）。`ai_inferred`（AI 推定的位置）已移除：推定的位置不再進草稿（ADR-043 D4）。
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Literal, Protocol

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

from ddm_v2.models.v2.policy import ModelingPolicyVersion
from ddm_v2.models.v2.row_record import RowStage
from ddm_v2.models.v2.wi_draft import WiDraftRow
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
from ddm_v2.models.v2.zone import SkuObjectZone
from ddm_v2.services.v2 import distance_service as dist
from ddm_v2.services.v2 import object_count_plan as ocp
from ddm_v2.services.v2.no_distance import distances

Severity = Literal["block", "auto", "hint"]
RowKind = Literal["draft", "row"]
LOCATION_FIELDS = ("object_vocab_id", "from_vocab_id", "to_vocab_id")
_ROLE_OF = {"object_vocab_id": "object", "from_vocab_id": "from", "to_vocab_id": "to"}
NO_DISTANCE = "not_applicable"


def no_distance_invalid(distance_status: str | None, seq: str | None, to_vocab_id: Any) -> bool:
    """標了「此動作無距離」但不合法：GM（沒填視為 GM）沒有「到哪裡」（ADR-049 D5／T4）。

    CM 是原地動作，GM 有目的地時可標；GM 缺目的地要補目的地（或把「到哪裡」選成和「從哪裡」一樣）。
    草稿檢查（`DistanceMissing`）、核准 gate、清單待辦數都用這一個判斷。"""
    return distance_status == NO_DISTANCE and (seq or "GM") == "GM" and not to_vocab_id


def distance_unmarked_clause() -> Any:
    """SQL 版（`wi_rows` 左接 `most_cycles`）：距離狀態為空，或標了無距離但不合法。與 `DistanceMissing` 同規則。

    沒有 cycle 的列（子查詢為 NULL）當 GM，和 Python 版「沒寫類型當 GM」一致。
    WiRow／MostCycle 只有這個函式用，延後到呼叫時才 import（本模組頂層只放檢查類別需要的 model；不是為了避開循環 import）。"""
    from sqlalchemy import and_, func, or_

    from ddm_v2.models.v2.worksheet import MostCycle, WiRow

    seq = select(MostCycle.seq_kind).where(MostCycle.wi_row_id == WiRow.id).scalar_subquery()
    seq_is_gm = func.coalesce(seq, "GM") == "GM"
    return or_(WiRow.distance_status.is_(None),
               and_(WiRow.distance_status == NO_DISTANCE, WiRow.to_vocab_id.is_(None), seq_is_gm))


def _uuid(v: Any) -> uuid.UUID | None:
    try:
        return v if isinstance(v, uuid.UUID) else (uuid.UUID(str(v)) if v else None)
    except ValueError:
        return None


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Severity
    field: str | None = None
    # 細節（例：哪些物件沒歸區）；只放 id 與代碼，不放文字
    detail: dict[str, Any] = dc_field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "field": self.field, "detail": self.detail}


@dataclass(frozen=True)
class RowView:
    """一列（草稿或工時表列）對檢查需要的內容。對外同一介面（ADR-041 §3.6 WorkRow 的唯讀部分）。"""

    id: uuid.UUID
    kind: RowKind
    status: str  # pending｜confirmed｜committed（草稿）；written（工時表列）
    content: dict[str, Any]
    parse_snapshot: dict[str, Any] | None = None
    unfilled_incomplete: bool = False
    compute_fingerprint: str | None = None  # row_stages.compute 的指紋（上次計算時）
    # 人改過距離狀態以外的內容（row_events 的 human_edit 有別的欄位；`substantive_edits`）。只改距離狀態
    # （例：批量標「此動作無距離」）不算「人處理過」，否則 ai_unknown_code 可以不看格位就放行
    human_edited: bool = False
    # 工時表列的 GM／CM（草稿從 `content.cycle.seq` 取）
    seq_kind: str | None = None
    # 數量提示要的事實（`work_rows_service` 算；沒給＝沒動過、沒有提醒）
    frequency_touched: bool = False  # 人動過「這一句做幾次」（含採用）
    fix_repeat_touched: bool = False  # 人動過鎖附那一格的重複次數
    count_note: dict[str, Any] | None = None  # `object_count` 的 detail（`object_count_plan.Reading.notes`）
    pick_missing: dict[str, Any] | None = None  # `pick_missing` 的 detail（`object_count_plan.Reading.missing`）

    def vocab(self, f: str) -> uuid.UUID | None:
        return _uuid(self.content.get(f))

    @property
    def distance_status(self) -> str | None:
        return self.content.get("distance_status")

    def has_location(self) -> bool:
        return any(self.vocab(f) is not None for f in LOCATION_FIELDS)

    @property
    def seq(self) -> str:
        return self.seq_kind or (self.content.get("cycle") or {}).get("seq") or "GM"


@dataclass
class CheckContext:
    worksheet_id: uuid.UUID
    layout_version_id: uuid.UUID | None
    zoned: set[uuid.UUID]
    distance_check_required: bool
    locator: dist.Locator | None = None
    policy_id: uuid.UUID | None = None
    recomputed: bool = False  # 確認時已經重算過：還是算不出距離的列要擋，不能再等「稍後會重算」

    def needs_own_zone(self, vocab_id: uuid.UUID, field: str, seq: str, *, has_from: bool = False) -> bool:
        """這個物件在這一格要不要自己的歸區（ADR-043 D1、D2）。不知道類別（沒有定位器）時保守當成要。

        零件只在座標取自它的拿料區時才要：GM 的目標物、而且沒寫從哪裡（寫了從哪裡，起點是從哪裡）。"""
        from ddm_v2.services.v2 import vocab_kinds as vk

        kind = self.locator.kind_of(vocab_id) if self.locator is not None else None
        if kind == vk.HAND:
            return False
        if kind == vk.PART and field == "object_vocab_id" and has_from:
            return False
        return not vk.uses_fixture(kind, _ROLE_OF[field], seq)

    def is_zoned(self, vocab_id: uuid.UUID) -> bool:
        canon = self.locator.canonical(vocab_id) if self.locator is not None else vocab_id
        return canon in self.zoned

    def current_fingerprint(self, row: RowView) -> str | None:
        if self.locator is None:
            return None
        from ddm_v2.services.v2.draft_distance_service import compute_fingerprint

        return compute_fingerprint(row.content, self.locator, self.policy_id)


class Specification(Protocol):
    code: str
    severity: Severity

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None: ...


class ObjectNotZoned:
    code, severity = "object_not_zoned", "block"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.distance_status == NO_DISTANCE:
            return None
        if row.kind == "row" and not ctx.distance_check_required:
            return None
        has_from = row.vocab("from_vocab_id") is not None
        missing = [f for f in LOCATION_FIELDS if (v := row.vocab(f)) is not None
                   and ctx.needs_own_zone(v, f, row.seq, has_from=has_from) and not ctx.is_zoned(v)]
        if not missing:
            return None
        return Issue(self.code, self.severity, missing[0],
                     {"fields": missing, "vocab_ids": [str(row.vocab(f)) for f in missing]})


class ParseIncomplete:
    code, severity = "parse_incomplete", "block"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind == "draft" and row.unfilled_incomplete:
            return Issue(self.code, self.severity, "cycle")
        return None


class AiUnknownCode:
    code, severity = "ai_unknown_code", "block"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        issues = (row.parse_snapshot or {}).get("issues") or []
        if row.kind == "draft" and "ai_unknown_code" in issues and not row.human_edited:
            return Issue(self.code, self.severity, "cycle")
        return None


def _snapshot_flags(row: RowView, prefix: str) -> list[str]:
    # 只收「等於 prefix」或「prefix:」開頭的字串：`ai_possible_duplicate_x`、`x_ai_semantic_mismatch:..` 這類長得像的不算。
    # `issues` 來自 JSONB，型別不可信，所以也濾掉非字串。
    issues = (row.parse_snapshot or {}).get("issues") or []
    return [i for i in issues if isinstance(i, str) and (i == prefix or i.startswith(f"{prefix}:"))]


class AiSemanticMismatch:
    """AI 選了原句沒有語意依據的 code（例：句中沒有「撕」，AI 卻選 `m_teartape`；ADR-049 D6）。只提示，不擋確認。

    人改過內容（`human_edited`）就不再提示，與 `AiUnknownCode` 同一個「人處理過」的定義。
    注意：`human_edited` 是整列一個旗標，改任何欄位都會讓 `ai_semantic_mismatch` 與 `ai_possible_duplicate`
    **兩個提示一併消失**（不分是哪個欄位被改；ADR-049 D6）。"""

    code, severity = "ai_semantic_mismatch", "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.human_edited:
            return None
        flags = _snapshot_flags(row, self.code)
        if not flags:
            return None
        codes = [f.split(":", 1)[1] for f in flags if ":" in f]
        return Issue(self.code, self.severity, "cycle", {"codes": codes})


class AiPossibleDuplicate:
    """同一句的相鄰 motion 內容完全相同（疑似 AI 重複展開；ADR-049 D6）。只提示，不刪、不擋確認。

    與 `AiSemanticMismatch` 共用同一個 `human_edited` 規則：人改過任何欄位，兩個提示一併消失。"""

    code, severity = "ai_possible_duplicate", "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.human_edited or not _snapshot_flags(row, self.code):
            return None
        return Issue(self.code, self.severity, "cycle")


def is_screw_fix(content: dict[str, Any] | None) -> bool:
    """草稿內容的 X 格選了「鎖附」。"""
    return ocp.Member(uuid.UUID(int=0), content or {}).is_screw_fix


def _dismissed(row: RowView, key: str) -> bool:
    return key in ((row.parse_snapshot or {}).get("dismissed") or [])


def _snapshot_suggestion(row: RowView, key: str) -> dict[str, Any] | None:
    """解析時記的數量建議（`parse_snapshot[key]`）；型別不可信（JSONB），n 不是 2 以上的整數就當沒有。"""
    sug = (row.parse_snapshot or {}).get(key)
    if not isinstance(sug, dict) or not isinstance(sug.get("n"), int) or isinstance(sug.get("n"), bool) or sug["n"] < 2:
        return None
    return sug


class RepeatSuggestion:
    """句子寫「用工具鎖 N 顆」：建議把「鎖附」那一格重複 N 次（ADR-049 A3）。只提示，不擋確認。

    只看「次數或那一格的重複有沒有被人動過」（含採用、改成這一句做 N 次）；改別的欄位不影響。
    那一格已改選別的動作，或按過「略過」，也不再提示。"""

    code, severity = "repeat_suggestion", "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.frequency_touched or row.fix_repeat_touched or _dismissed(row, self.code):
            return None
        sug = _snapshot_suggestion(row, "repeat_suggestion")
        if sug is None or not isinstance(sug.get("slot"), str) or not is_screw_fix(row.content):
            return None
        return Issue(self.code, self.severity, "cycle",
                     {"n": sug["n"], "slot": sug["slot"], "evidence": str(sug.get("evidence") or "")[:200]})


class ObjectCount:
    """句子寫了數量，而這一列的次數可能少算（ADR-049 2026-12-31、2027-01-01 追記）。只提示，不擋確認。

    要提醒哪一列、說什麼由 `object_count_plan` 依目前內容算（`RowView.count_note`）；次數對了、人改過次數，或按「略過」就不再顯示。
    同一列已有 `repeat_suggestion`（說的是同一件事、還帶採用鈕）就不重複。"""

    code, severity = "object_count", "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.count_note is None or RepeatSuggestion().check(row, ctx) is not None:
            return None
        return Issue(self.code, self.severity, "cycle" if row.count_note["screw_fix"] else None, row.count_note)


class PickMissing:
    """句子寫「一次拿 N 個 X」，卻沒有拿 X 的列。改次數補不了這一列，所以只有按「略過」或真的有了那一列才消失。只提示，不擋確認。"""

    code = "pick_missing"
    severity: Severity = "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        return Issue(self.code, self.severity, None, row.pick_missing) if row.kind == "draft" and row.pick_missing is not None else None


G_COLLECT_CODE = "g_pick_collect"  # 「拿取(收集)」：一次拿多個


def picks_multiple(content: dict[str, Any] | None) -> bool:
    """草稿內容的 G 格選了「拿取(收集)」。`content` 是 JSONB，型別不對就當沒有。"""
    cycle = (content or {}).get("cycle")
    g2 = cycle.get("g2") if isinstance(cycle, dict) else None
    return isinstance(g2, dict) and g2.get("g_code") == G_COLLECT_CODE


class MultiPickup:
    """G 格選了「拿取(收集)」：標準 WI 一次只能拿一個，一次抓多個會掉件（ADR-049 2026-12-31 追記）。只提示，不擋確認。

    與 AI 提示不同，**不看 `human_edited`**：問題在目前選的動作本身，人手動選的也要提示。按過「略過」就不再顯示。"""

    code, severity = "multi_pickup", "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or _dismissed(row, self.code) or not picks_multiple(row.content):
            return None
        return Issue(self.code, self.severity, "cycle")


def _said_hand(row: RowView) -> dict[str, Any]:
    h = (row.parse_snapshot or {}).get("hand")
    return h if isinstance(h, dict) else {}


class HandMissing:
    """草稿沒有手別、句子也沒寫：只讓人看得出來、可以補。敘述不寫手，寫入工時表也照樣是空的；不影響 TMU。"""

    code = "hand_missing"
    severity: Severity = "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.content.get("hand") or _said_hand(row).get("unclear") is True:
            return None
        return Issue(self.code, self.severity, "hand")


class HandUnclear:
    """句子有寫到手，但對不出這一列是哪一隻（有左有右、「一手…」）：不猜，請人填。"""

    code = "hand_unclear"
    severity: Severity = "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.content.get("hand") or _said_hand(row).get("unclear") is not True or _dismissed(row, self.code):
            return None
        return Issue(self.code, self.severity, "hand")


class HandDiffers:
    """Excel 或人選的手別和句子寫的不同：照選的用，只提醒。"""

    code = "hand_differs"
    severity: Severity = "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        said, hand = _said_hand(row), row.content.get("hand")
        if row.kind != "draft" or row.human_edited or _dismissed(row, self.code) or said.get("source") != "given":
            return None
        if not hand or said.get("said") not in ("LH", "RH", "BH") or said["said"] == hand:
            return None
        return Issue(self.code, self.severity, "hand", {"said": said["said"], "hand": hand})


class NameFragment:
    """AI 的名稱是工具詞被切壞的片段，補不回來：那一格留空，請人選。"""

    code = "name_fragment"
    severity: Severity = "hint"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        bad = (row.parse_snapshot or {}).get("name_fragment")
        if row.kind != "draft" or not isinstance(bad, dict) or _dismissed(row, self.code):
            return None
        left = {k: v for k, v in bad.items() if isinstance(v, str) and row.vocab(f"{k}_vocab_id") is None}
        return Issue(self.code, self.severity, f"{next(iter(left))}_vocab_id", {"fragments": left}) if left else None


def _has_distances(row: RowView) -> bool:
    """距離有值，只是狀態還沒標：不可以說「缺距離」。草稿有任何一格是 0（多半是算不出來）就還是缺。"""
    cycle = row.content.get("cycle") or {}
    filled = [any(distances(s, cycle.get(s)) or ()) for s in ("a0", "m3" if row.seq == "CM" else "a3", "a6")]
    return any(filled) if row.kind == "row" else all(filled)


class DistanceMissing:
    code, severity = "distance_missing", "block"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.distance_status is not None and not no_distance_invalid(
                row.distance_status, row.seq, row.vocab("to_vocab_id")):
            return None
        if row.kind == "row" and not ctx.distance_check_required:
            return None
        if row.distance_status == NO_DISTANCE:
            # 標了無距離但 GM 缺「到哪裡」（走到這裡必為無效的無距離）：直接回傳，刻意略過歸區與過期判斷——
            # 無距離的列不算距離，歸區與重算都不會讓它變有效，只有補目的地才行
            return Issue(self.code, self.severity, "to_vocab_id", {"reason": "to_missing"})
        if ObjectNotZoned().check(row, ctx) is not None:
            return None  # 先歸區；歸區後重算會補上距離狀態
        if not ctx.recomputed and ComputeStale().check(row, ctx) is not None:
            return None  # 確認時會自動重算，重算後再判斷
        if row.seq == "GM" and row.has_location() and row.vocab("to_vocab_id") is None:
            # 句子沒寫「到哪裡」（AI 推定的位置不採用，ADR-043 D4）：打開「到哪裡」讓人補
            return Issue(self.code, self.severity, "to_vocab_id", {"reason": "to_missing"})
        return Issue(self.code, self.severity, "distance_status", {"reason": "not_marked"} if _has_distances(row) else {})


class ComputeStale:
    code, severity = "compute_stale", "auto"

    def check(self, row: RowView, ctx: CheckContext) -> Issue | None:
        if row.kind != "draft" or row.status != "pending" or row.distance_status == NO_DISTANCE:
            return None  # 人標了「此動作無距離」：不必算
        if row.distance_status is None and ((row.parse_snapshot or {}).get("no_distance") or {}).get("recompute") is True \
                and row.has_location():
            return Issue(self.code, self.severity, None, {"reason": "no_distance_removed"})  # 取消了「此動作無距離」：清成 0 的距離要重算
        if row.compute_fingerprint is None:
            # 有位置但從沒算過：確認時一起算（沒有位置的不必算，交給 distance_missing）
            return Issue(self.code, self.severity, None, {"reason": "never_computed"}) if row.has_location() else None
        now = ctx.current_fingerprint(row)
        if now is None or now == row.compute_fingerprint:
            return None
        return Issue(self.code, self.severity, None)


# 順序＝畫面上的顯示順序（先擋下，再自動，最後提示）
SPECIFICATIONS: tuple[Specification, ...] = (ParseIncomplete(), AiUnknownCode(), ObjectNotZoned(), DistanceMissing(),
                                            ComputeStale(), AiSemanticMismatch(), AiPossibleDuplicate(), RepeatSuggestion(),
                                            ObjectCount(), PickMissing(), MultiPickup(), NameFragment(), HandUnclear(), HandDiffers(), HandMissing())


def checks(row: RowView, ctx: CheckContext, specs: Sequence[Specification] = SPECIFICATIONS) -> list[Issue]:
    return [i for s in specs if (i := s.check(row, ctx)) is not None]


def blocking(issues: Iterable[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "block"]


# 「建議看一下」的提示（只提示、不擋確認，算進「待處理」）。名稱沿用 AI_REVIEW，但 `multi_pickup` 也會出現在手動列。
# 前端 `logic.ts` 的 AI_REVIEW_CODES 要與這裡同步。
AI_REVIEW_CODES = frozenset({"ai_semantic_mismatch", "ai_possible_duplicate", "repeat_suggestion", "object_count", "pick_missing",
                             "multi_pickup", "name_fragment", "hand_unclear", "hand_differs"})


def needs_ai_review(issues: Iterable[Issue]) -> bool:
    return any(i.code in AI_REVIEW_CODES for i in issues)


# ── 情境 ──

async def build_context(session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion) -> CheckContext:
    """唯讀：釘住的設置版本（還沒釘＝沒有設置，不回退 SKU 最新版；ADR-047 D6）、這一版已歸區的物件、計算指紋要用的定位器與政策。"""
    layout_id = ws.layout_version_id
    zoned = set((await session.execute(
        select(SkuObjectZone.vocab_item_id).where(SkuObjectZone.layout_version_id == layout_id)
    )).scalars()) if layout_id else set()
    loc = await dist.locator(session, layout_id, ws)  # 含詞彙類別、合併對應、預設治具（ADR-043）
    policy = (await session.get(ModelingPolicyVersion, ws.modeling_policy_version_id)
              if ws.modeling_policy_version_id else None)
    return CheckContext(worksheet_id=ws.id, layout_version_id=layout_id, zoned=zoned,
                        distance_check_required=bool(ws.distance_check_required), locator=loc,
                        policy_id=policy.id if policy else None)


@dataclass(frozen=True)
class QuantityFacts:
    frequency_touched: set[uuid.UUID] = dc_field(default_factory=set)
    fix_repeat_touched: set[uuid.UUID] = dc_field(default_factory=set)
    notes: dict[uuid.UUID, dict[str, Any]] = dc_field(default_factory=dict)
    missing: dict[uuid.UUID, dict[str, Any]] = dc_field(default_factory=dict)


def draft_view(d: WiDraftRow, stages: dict[str, RowStage] | None = None,
               edited: set[uuid.UUID] | None = None, hints: QuantityFacts | None = None) -> RowView:
    """`edited`：`substantive_edits` 的結果；沒給時保守當成沒改過（ai_unknown_code 照樣擋）。
    `hints`：數量提示要的事實；只看擋下問題時不必給。"""
    from ddm_v2.services.v2.wi_draft_service import is_unfilled_incomplete

    st = stages or {}
    comp = st.get("compute")
    return RowView(id=d.id, kind="draft", status=d.status, content=dict(d.content or {}),
                   parse_snapshot=d.parse_snapshot, unfilled_incomplete=is_unfilled_incomplete(d),
                   compute_fingerprint=comp.fingerprint if comp is not None else None,
                   human_edited=d.id in (edited or set()),
                   frequency_touched=hints is not None and d.id in hints.frequency_touched,
                   fix_repeat_touched=hints is not None and d.id in hints.fix_repeat_touched,
                   count_note=hints.notes.get(d.id) if hints is not None else None,
                   pick_missing=hints.missing.get(d.id) if hints is not None else None)


# human_edit 事件改過距離狀態以外的欄位（changes 的鍵）。按「採用」改次數的（detail.adopted_from，含原列與跟著改的列）不算：
# 只同意了次數，沒有核對格位（與「略過」一致）。標「此動作無距離」時系統跟著清成 0 的距離（detail.no_distance）同樣不算。
# 「已核對」（`work_rows_service.REVIEWED_AI_UNKNOWN_CODE`）也是這種事件：它的鍵不是 distance_status，所以算人處理過；日後若把這裡改成欄位白名單，要把它列進去（有測試擋）
_SUBSTANTIVE_SQL = text(
    "SELECT DISTINCT e.row_id FROM row_events e WHERE e.worksheet_id = :ws AND e.stage = 'human_edit' "
    "AND e.row_id = ANY(:ids) AND jsonb_typeof(e.changes) = 'object' "
    "AND NOT jsonb_exists(e.detail, 'adopted_from') AND NOT jsonb_exists(e.detail, 'no_distance') "
    "AND EXISTS (SELECT 1 FROM jsonb_object_keys(e.changes) k WHERE k <> 'distance_status')"
).bindparams(bindparam("ws", type_=PG_UUID(as_uuid=True)), bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=True))))


async def substantive_edits(session: AsyncSession, worksheet_id: uuid.UUID,
                            ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """人改過距離狀態以外內容的列（看完整歷史，不只最後一次修改）。"""
    if not ids:
        return set()
    return set((await session.execute(_SUBSTANTIVE_SQL, {"ws": worksheet_id, "ids": list(ids)})).scalars())


# 人動過的「這一句做幾次」與鎖附那一格的重複次數。changes 超過上限時只剩 keys（row_records._bounded）：看不出改了什麼，保守當成動過
_X4_REPEAT = "coalesce(e.changes -> 'cycle.x4' -> {} ->> 'repeat_count', '1')"
_QUANTITY_SQL = text(
    "SELECT e.row_id, bool_or(jsonb_exists(e.changes, 'frequency') OR coalesce(jsonb_exists(e.changes -> 'keys', 'frequency'), false)), "
    f"bool_or((jsonb_exists(e.changes, 'cycle.x4') AND {_X4_REPEAT.format(0)} <> {_X4_REPEAT.format(1)}) "
    "OR coalesce(jsonb_exists(e.changes -> 'keys', 'cycle.x4'), false)) "
    "FROM row_events e WHERE e.worksheet_id = :ws AND e.stage = 'human_edit' AND e.row_id = ANY(:ids) "
    "AND jsonb_typeof(e.changes) = 'object' GROUP BY e.row_id"
).bindparams(bindparam("ws", type_=PG_UUID(as_uuid=True)), bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=True))))


async def quantity_edits(session: AsyncSession, worksheet_id: uuid.UUID,
                         ids: Sequence[uuid.UUID]) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """（人動過「這一句做幾次」的列, 人動過鎖附重複次數的列）。看完整歷史，改回原值也算。"""
    if not ids:
        return set(), set()
    rows = (await session.execute(_QUANTITY_SQL, {"ws": worksheet_id, "ids": list(ids)})).all()
    return {r[0] for r in rows if r[1]}, {r[0] for r in rows if r[2]}


async def stages_by_row(session: AsyncSession, worksheet_id: uuid.UUID,
                        ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, dict[str, RowStage]]:
    out: dict[uuid.UUID, dict[str, RowStage]] = {}
    if not ids:
        return out
    for s in (await session.execute(
            select(RowStage).where(RowStage.worksheet_id == worksheet_id, RowStage.row_id.in_(list(ids))))).scalars():
        out.setdefault(s.row_id, {})[s.stage] = s
    return out
