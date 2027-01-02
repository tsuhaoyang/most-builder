"""工作區編輯區（ADR-038 D2／D3）的請求與回應形狀。"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ddm_v2.schemas.v2.most import CycleIn
from ddm_v2.schemas.v2.vocab import VocabKindOut
from ddm_v2.schemas.v2.worksheet import DistanceStatus
from ddm_v2.services.v2.object_count_plan import KeepReason

DraftSource = Literal["manual", "ai_service", "rule_based", "imported"]
DraftStatus = Literal["pending", "confirmed", "committed"]
StaleReason = Literal["rule_set_changed", "import_row_changed"]
Hand = Literal["LH", "RH", "BH"]

MAX_DRAFTS_PER_REQUEST = 200
# 一列草稿內容序列化後的上限：CycleIn 的子物件（m_components、p_addon_codes、modifiers…）本身沒有長度上限，
# 草稿又會持久化、在寫入時再算一次，所以在入口擋住超大內容
MAX_CONTENT_BYTES = 16_384


def _non_finite_path(value: Any, path: str = "") -> str | None:
    """回傳第一個 NaN／±Inf 的位置；都有限則 None。JSONB 存不下非有限數，引擎拿到也會算出 nan TMU。"""
    if isinstance(value, float) and not math.isfinite(value):
        return path or "."
    if isinstance(value, dict):
        for k, v in value.items():
            hit = _non_finite_path(v, f"{path}.{k}" if path else str(k))
            if hit:
                return hit
    if isinstance(value, list):
        for i, v in enumerate(value):
            hit = _non_finite_path(v, f"{path}[{i}]")
            if hit:
                return hit
    return None


class WiDraftContent(BaseModel):
    """一列草稿的內容：同 `WiRowSaveIn`，去掉 id／seq_no（寫入時才決定）與 level（寫入時留空，ADR-037 D5）。"""

    model_config = ConfigDict(extra="forbid")

    sub_activity: str | None = Field(default=None, max_length=500)
    key_parts: str | None = Field(default=None, max_length=500)
    hand: Hand | None = None
    object_vocab_id: uuid.UUID | None = None
    from_vocab_id: uuid.UUID | None = None
    to_vocab_id: uuid.UUID | None = None
    tool_vocab_id: uuid.UUID | None = None
    component_vocab_id: uuid.UUID | None = None  # ADR-040 V2
    frequency: float = Field(default=1, gt=0, le=10_000)
    wi_group: str | None = Field(default=None, max_length=200)
    narrative: str | None = Field(default=None, max_length=2000)
    distance_status: DistanceStatus | None = None  # ADR-038 D6；寫入時帶到工時表
    cycle: CycleIn

    @field_validator("wi_group", mode="before")
    @classmethod
    def _norm_wi_group(cls, v: Any) -> str | None:
        if v is None:
            return None
        s = str(v).strip()
        return s or None

    @model_validator(mode="after")
    def _bounded_and_finite(self) -> WiDraftContent:
        dumped = self.model_dump(mode="python")
        bad = _non_finite_path(dumped)
        if bad:
            raise ValueError(f"non-finite number at {bad}")
        if len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False)) > MAX_CONTENT_BYTES:
            raise ValueError(f"draft content exceeds {MAX_CONTENT_BYTES} bytes")
        return self


class WiDraftCreateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: WiDraftContent
    # 同一句拆出的 motion 共用；沒給就自成一組
    group_key: str | None = Field(default=None, min_length=1, max_length=200)
    order_in_group: int = Field(default=0, ge=0, le=10_000)


class WiDraftCreateIn(BaseModel):
    """手動新增草稿列（ADR-038 D2：手動列也進編輯區）。AI／匯入的草稿由後端產生（W3），不經此端點。"""

    model_config = ConfigDict(extra="forbid")

    items: list[WiDraftCreateItem] = Field(min_length=1, max_length=MAX_DRAFTS_PER_REQUEST)


class WiDraftPatchIn(BaseModel):
    """修改一列；改了內容就回到 pending（要重新確認）。"""

    model_config = ConfigDict(extra="forbid")

    content: WiDraftContent
    # 抽屜裡標了「此動作無距離」、還沒存就改標「手動」：畫面上的 0 是人看著認可的，系統不再重填
    distances_seen: bool = False


class WiDraftOut(BaseModel):
    id: uuid.UUID
    worksheet_id: uuid.UUID
    group_key: str
    order_in_group: int
    sort_order: int
    source: DraftSource
    status: DraftStatus
    content: dict[str, Any]
    ai_candidates: dict[str, Any] | None = None
    ai_parse_run_id: uuid.UUID | None = None
    import_row_id: uuid.UUID | None = None
    source_revision: int | None = None
    created_by: str
    created_at: datetime
    updated_by: str | None = None
    updated_at: datetime
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    committed_by: str | None = None
    committed_at: datetime | None = None
    committed_wi_row_id: uuid.UUID | None = None
    # W3（v2_0053）
    source_rule_set_id: uuid.UUID | None = None
    parse_snapshot: dict[str, Any] | None = None  # 解析當下的 complete／issues 等；人工草稿沒有解析紀錄：null，或只有事後寫入的鍵（distance、dismissed）
    stale_reason: StaleReason | None = None
    # v2_0064：原話與上傳檔列號（讀取時由匯入列／parse_snapshot 帶出，不是草稿的欄位）
    source_text: str | None = None
    source_row_no: int | None = None


class WiDraftListOut(BaseModel):
    worksheet_id: uuid.UUID
    items: list[WiDraftOut]


class WiDraftCommitOut(BaseModel):
    worksheet_id: uuid.UUID
    revision_no: int
    committed: list[WiDraftOut]


class WiDraftFromSentenceIn(BaseModel):
    """單句解析後寫進編輯區（ADR-038 D2 情境 2）。規則版本取工時表的，不由前端指定。"""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    # MOST 已知的手別（使用者輸入）；給了才和 ai_service 的手別提示比對，不採信 ai_service 的值
    hand: Hand | None = None
    # 作業名稱；沒給就用原句（ADR-037 D5：Excel 欄 → 使用者輸入 → 原句）
    wi_group: str | None = Field(default=None, max_length=200)


class WiDraftDegradeReason(BaseModel):
    """AI 為什麼沒有結果（`status=degraded` 時）。只含 MOST 的分類代碼；維運細節（設定、金鑰）只在 run 與 log。

    `error_kind` 是 `AiServiceErrorKind` 的值，或 MOST 端的 `misconfigured`／`internal_error`／`empty_result`／
    `unknown`；前端依它顯示 zh-TW／en 文案，不認得的顯示通用說明。這不是錯誤回應（請求本身成功），所以不走
    ADR-034 錯誤信封碼。
    """

    error_kind: str
    upstream_code: str | None = None


class WiDraftParseInfo(BaseModel):
    run_id: uuid.UUID | None = None
    status: Literal["ai_service", "degraded", "rule_based"]
    reason: WiDraftDegradeReason | None = None
    routing_status: str
    routing_reasons: list[str]


class WiDraftFromSentenceOut(BaseModel):
    worksheet_id: uuid.UUID
    group_key: str
    items: list[WiDraftOut]
    ai: WiDraftParseInfo


class WiDraftBlankFromImportIn(BaseModel):
    """沒有產生草稿的 Excel 列 → 空白草稿（ADR-038 W5）。"""

    model_config = ConfigDict(extra="forbid")

    import_row_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_DRAFTS_PER_REQUEST)


# ════════ 步驟 1 子步驟：物件歸區與計算（ADR-040 D1，V3）════════


class SimilarObjectOut(BaseModel):
    vocab_item_id: uuid.UUID
    name_zh: str
    name_en: str | None
    kind: VocabKindOut
    candidate: bool
    mergeable: bool  # 新的是候選、這個是正式詞彙：可以在步驟 3 合併


class NotSameIn(BaseModel):
    """「不是同一個」：同 SKU 不再提示這一對（ADR-043 D5）。"""

    model_config = ConfigDict(extra="forbid")
    vocab_item_id: uuid.UUID
    other_vocab_item_id: uuid.UUID


class DraftObjectOut(BaseModel):
    vocab_item_id: uuid.UUID
    kind: VocabKindOut
    name_zh: str
    name_en: str | None
    roles: list[Literal["object", "component", "from", "to", "tool"]]
    draft_count: int
    zone_id: uuid.UUID | None
    candidate: bool
    # ADR-043 D1：要不要歸區（零件只在當 GM 目標物時要；其他角色用治具區座標）、目前的歸區是否符合類別
    needs_zone: bool = True
    zone_ok: bool = True
    # ADR-043 D5：這個 SKU 其他版本的工時表用過（沿用上一版）；新出現的物件附名稱相似的上一版物件
    carried: bool = False
    similar: list[SimilarObjectOut] = []


class DraftObjectsOut(BaseModel):
    worksheet_id: uuid.UUID
    sku_id: uuid.UUID
    objects: list[DraftObjectOut]
    drafts_without_object: int  # 沒有任何物件的草稿（例：目視確認）：沒有距離可算
    # ADR-043 D2：釘住版本的治具區；兩個以上時零件在產品上的座標用工時表的預設治具（沒指定＝需 IE 裁決）
    fixture_zone_ids: list[uuid.UUID] = []
    default_fixture_zone_id: uuid.UUID | None = None


class DraftComputeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 不給＝全部待確認的草稿
    draft_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=1000)


class DraftEndpointOut(BaseModel):
    role: str  # person｜from｜object｜to
    vocab_item_id: uuid.UUID | None = None
    zone_id: uuid.UUID | None = None
    point: list[float] | None = None
    source: str | None = None  # person_offset｜dsx_operator｜zone_center｜object_coordinate
    point_source: str | None = None  # dsx_zone（區域中心來自 DSX 區域同步）
    layout_version_id: uuid.UUID | None = None
    reason: str | None = None


class DraftSlotOut(BaseModel):
    slot: Literal["a0", "a3", "m3", "a6"]
    status: Literal["suggested", "needs_ie", "unavailable", "kept_manual", "not_needed"]  # not_needed：m3 非 ladder
    field: str | None
    distance_cm: float | None
    reason: str | None
    start: DraftEndpointOut
    end: DraftEndpointOut


class DraftBOut(BaseModel):
    slot: Literal["b1", "b4"]
    status: Literal["suggested", "needs_ie", "unchanged", "unavailable"]
    b_code: str | None
    z_cm: float | None
    reason: str | None
    applied: bool = False


class DraftComputeRowOut(BaseModel):
    draft_id: uuid.UUID
    status: Literal["computed", "skipped_confirmed"]
    distance_status: DistanceStatus | None
    slots: list[DraftSlotOut]  # 同 parse_snapshot.distance.slots
    b: list[DraftBOut]


class DraftComputeOut(BaseModel):
    worksheet_id: uuid.UUID
    rows: list[DraftComputeRowOut]


# ════════ 步驟 4 統一列表（ADR-041 §2.6、§3.4，F2）════════

IssueSeverity = Literal["block", "auto", "hint"]
IssueCode = Literal["object_not_zoned", "parse_incomplete", "ai_unknown_code", "distance_missing", "compute_stale",
                    "ai_semantic_mismatch", "ai_possible_duplicate", "repeat_suggestion", "object_count",
                    "pick_missing", "multi_pickup", "name_fragment", "hand_unclear", "hand_differs", "hand_missing"]
WorkRowKind = Literal["draft", "row"]
WorkRowStatus = Literal["pending", "confirmed", "written"]


class RowIssueOut(BaseModel):
    """讀取時算的檢查結果（不存）。`field`＝抽屜裡要打開的欄位；`detail` 只放 id 與代碼。"""

    code: IssueCode
    severity: IssueSeverity
    field: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class RowStageOut(BaseModel):
    outcome: str
    actor: str
    occurred_at: datetime


class ObjectCountKeptOut(BaseModel):
    row_id: uuid.UUID
    reason: KeepReason


class ObjectCountPlanOut(BaseModel):
    """按「採用：這一句做 N 次」會改哪些列（清單預覽），或剛剛改了哪些列（採用的回應）。`kept`：同一句不改的列與原因。"""

    n: int
    changed: list[uuid.UUID]
    kept: list[ObjectCountKeptOut]


class WorkRowOut(BaseModel):
    """一列：已寫入的工時表列（kind=row）或未寫入的草稿（kind=draft）。同一個 id 一生不變（ADR-041 §3.2 D1）。"""

    id: uuid.UUID
    kind: WorkRowKind
    status: WorkRowStatus
    position: int
    hand: str | None = None
    wi_group: str | None = None
    narrative: str | None = None
    narrative_en: str | None = None
    total_tmu: float | None = None  # 只有已寫入的列（TMU 由引擎在寫入時算）
    frequency: float | None = None
    distance_status: str | None = None
    source: str | None = None
    stages: dict[str, RowStageOut]
    stale_reason: str | None = None  # 草稿被退回待確認的原因（ADR-037 D5）
    # v2_0064：原話（上傳或輸入的那一句）。同一句拆出的列 `source_group_key` 相同；人工新增三欄皆空。唯讀，不可由前端改
    source_text: str | None = None
    source_group_key: str | None = None
    source_row_no: int | None = None  # 上傳檔的列號
    issues: list[RowIssueOut]
    object_count_plan: ObjectCountPlanOut | None = None  # 可以按「採用」時才有（ADR-049 2027-01-01 追記）


class WorkRowsSummaryOut(BaseModel):
    total: int
    written: int
    unconfirmed: int  # 還沒寫入的草稿（待確認＋已確認）
    pending: int  # 其中待確認的
    blocked_rows: int  # 有「擋下」問題的草稿數（已寫入的列不算：確認只檢查草稿）
    review_rows: int  # 沒有擋下問題、但有未處理的審核提示（hint）的草稿數；前端「待處理」＝blocked_rows＋review_rows
    by_code: dict[str, int]


class WorkRowsOut(BaseModel):
    worksheet_id: uuid.UUID
    revision_no: int
    layout_version_id: uuid.UUID | None = None
    items: list[WorkRowOut]
    summary: WorkRowsSummaryOut


class WorkRowsConfirmIn(BaseModel):
    """確認全部未確認的列並寫入工時表（ADR-041 §1 只確認一次）。必帶 `base_revision`（樂觀鎖）。"""

    model_config = ConfigDict(extra="forbid")
    base_revision: int = Field(ge=1)


class RowEventOut(BaseModel):
    stage: str
    outcome: str
    actor: str
    occurred_at: datetime
    detail: dict[str, Any]
    changes: dict[str, Any] | None = None


class RowReviewOut(BaseModel):
    """「已核對」的結果。`recorded=False`＝這一列早已核對或被人改過，這次沒有新增紀錄。"""

    row_id: uuid.UUID
    recorded: bool


DismissableHint = Literal["repeat_suggestion", "object_count", "pick_missing", "multi_pickup", "name_fragment", "hand_unclear",
                          "hand_differs"]  # 可略過的提示（單一來源；服務層由此取清單）


class RowDismissIn(BaseModel):
    """「略過」提示（ADR-049 A4、2026-12-31 追記）。`code`：要略過的提示。"""

    model_config = ConfigDict(extra="forbid")

    code: DismissableHint


class ObjectCountAdoptIn(BaseModel):
    """採用「這一句做 N 次」。`expected_row_ids`：畫面上說會改的列（含原列）；和現在不同就 409，不改任何一列。"""

    model_config = ConfigDict(extra="forbid")

    expected_row_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


class RowEventsOut(BaseModel):
    row_id: uuid.UUID
    items: list[RowEventOut]
