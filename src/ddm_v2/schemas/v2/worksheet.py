"""v2 worksheet 持久化契約：存整份 WI（rows = wi_row + cycle + level）。"""
from __future__ import annotations

import math
import uuid
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from ddm_v2.schemas.v2.most import CycleIn


class LevelFieldsIn(BaseModel):
    coefficient: float = 1
    ascription: str | None = None
    level: str | None = None
    countersignature: str | None = None
    parent_countersignature: str | None = None
    order: int | None = None
    number: str | None = None
    number_count: int | None = None
    machine_count: int = 1
    manpower: int = 1
    # ── LB 標記欄（ADR-035 D7）──
    worker_cub: str | None = None
    offline: bool = False
    segment: str | None = None
    station_pin: int | None = None
    is_general: bool = False
    general_role: str | None = None
    merge_lock: bool = False
    action_type: str | None = None
    machine_unattended: bool | None = None  # 三態（ADR-035 D10 §3.4）：null=未答/false=要顧/true=不用顧


# ADR-038 D6：每列距離狀態。confirmed＝系統算出或 DSX 查到、經人確認；manual＝人工填；
# not_applicable＝此動作無距離。None＝沒標示。
DistanceStatus = Literal["confirmed", "manual", "not_applicable"]
_Cm = Annotated[float, Field(ge=0, le=100_000, allow_inf_nan=False)]


class ClearedDistanceIn(BaseModel):
    """標「此動作無距離」時清掉的距離（公分）：A＝[伸手, 腳步]，M＝各分量。"""

    model_config = ConfigDict(extra="forbid")

    a0: Annotated[list[_Cm], Field(min_length=2, max_length=2)] | None = None
    a3: Annotated[list[_Cm], Field(min_length=2, max_length=2)] | None = None
    m3: Annotated[list[_Cm], Field(min_length=1, max_length=50)] | None = None
    a6: Annotated[list[_Cm], Field(min_length=2, max_length=2)] | None = None


def _three_decimals(v: float) -> float:
    if not math.isfinite(v):
        raise ValueError("次數必須是有限的數字")
    if 0 < v < 0.0005:  # 欄位會存成 0（上下限由 Field 檢查，這裡只補這一段）
        raise ValueError("次數四捨五入到三位小數後必須大於 0")
    if abs(v * 1000 - round(v * 1000)) >= 1e-6:
        raise ValueError("次數的小數最多三位")
    return v


# 這一句做幾次：草稿（`WiDraftContent`）與工時表列共用同一套規則；小數最多三位（欄位是 Numeric(10,3)，多的會被靜默改掉）
Frequency = Annotated[float, AfterValidator(_three_decimals), Field(gt=0, le=10_000)]


class WiRowSaveIn(BaseModel):
    id: uuid.UUID                       # 前端生成的穩定 id（F4）
    seq_no: int
    sub_activity: str | None = None
    key_parts: str | None = None
    hand: str | None = None
    object_vocab_id: uuid.UUID | None = None
    from_vocab_id: uuid.UUID | None = None
    to_vocab_id: uuid.UUID | None = None
    tool_vocab_id: uuid.UUID | None = None
    component_vocab_id: uuid.UUID | None = None  # ADR-040 V2：元件（目標物身上被操作的部位）
    frequency: Frequency = 1
    simo_group_id: str | None = None            # SIMO 標記＋配對資訊（ADR-020：非空＝該列貢獻 0；主列不標記）
    simo_with_row_id: uuid.UUID | None = None   # 輸入形式（E5 配對，service 僅標記從屬列）
    narrative: str | None = None        # 敘述（前端合成；存 most_cycles.narrative_zh，供匯出 METHOD）
    wi_group: str | None = Field(default=None, max_length=200)  # 作業名稱（ADR-035 D10）
    # ADR-038 D6：未帶＝保留該列既有值（id 沿用時）；帶 null＝清除
    distance_status: DistanceStatus | None = None
    # 標「無距離」（或之後改「手動」）的列清掉了哪些距離，記進處理紀錄供日後放回；未帶＝不知道（舊用戶端）
    cleared_distance: ClearedDistanceIn | None = None
    cycle: CycleIn
    level: LevelFieldsIn = Field(default_factory=LevelFieldsIn)

    @field_validator("wi_group", mode="before")
    @classmethod
    def _norm_wi_group(cls, v: Any) -> str | None:
        """strip；空字串一律正規化為 None（§3.1）。"""
        if v is None:
            return None
        s = str(v).strip()
        return s or None


class WorksheetSaveIn(BaseModel):
    rows: list[WiRowSaveIn] = Field(default_factory=list)
    # 工序表級寬放%（data-model §2.5）：選填；未帶＝不動既有值（加法相容），帶 null＝清除。
    allowance_percent: float | None = Field(default=None, ge=0)
    # R1：樂觀鎖；過渡期可省略（legacy），前端應一律送。
    base_revision: int | None = Field(default=None, ge=1)


class DefaultRuleSetInfo(BaseModel):
    """工序表建立時凍結的 default rule-set 快照的**現況**狀態（ADR-023 §3.4-4 警示徽章用）。

    ⚠️ 純顯示層資料：僅供前端判斷「本工序表用的是不是已下架版本」以顯示徽章。
    不進計算路徑——cycle 的回放仍由各列快照的 rule_set_id 決定（回放鐵則）。
    """
    code: str
    status: str          # draft / published / retired
    is_active: bool


class PolicyVersionInfo(BaseModel):
    """Worksheet 建立／clone 時 snapshot 的 policy 現況（R2a；顯示／追溯，不進 MOST 計算）。"""

    id: uuid.UUID
    code: str
    version_no: int
    name: str
    status: str  # draft / published / retired
    validator_revision: str | None = None
    output_contract_version: str | None = None


class WorksheetReadOut(BaseModel):
    worksheet_id: uuid.UUID
    status: str
    rows: list[dict[str, Any]]
    total_tmu: float
    # 時間投影：normal＝引擎輸出；standard＝normal×(1+allowance%/100)，allowance 未設時為 null。
    normal_seconds: float
    allowance_percent: float | None = None
    standard_seconds: float | None = None
    # ADR-023 §3.4-4：default_rule_set_id 是建立時凍結的快照；此欄帶其現況狀態供警示徽章。
    # default_rule_set_id 可為 NULL → 此欄為 null，前端不顯示徽章。
    default_rule_set: DefaultRuleSetInfo | None = None
    # R2a：policy snapshot（遷移前可能 null）
    modeling_policy: PolicyVersionInfo | None = None
    level_policy: PolicyVersionInfo | None = None
    # R1 / ADR-027
    revision_no: int = 1
    content_hash: str | None = None
    # ADR-038 D6：true＝核准需每列都有距離狀態（經新工作區寫入後開啟）
    distance_check_required: bool = False
    # ADR-046：工序關係來源。level＝由排推導（舊）；explicit＝每列直接存要先做完哪些動作（GET /precedence）
    precedence_mode: Literal["level", "explicit"] = "level"
    last_edited_by: str | None = None
    last_edited_at: str | None = None


class WorksheetCloneIn(BaseModel):
    """另存新版（ADR-047 D3）。`carry`＝沿用上一版的工作站設置（預設）；`fresh`＝從 DSX 預設工作站重新開始。"""

    layout_mode: Literal["carry", "fresh"] = "carry"


class WorksheetCloneOut(BaseModel):
    """另存新版的回應。`layout_mode`＝實際結果（來源沒有設置時要求 carry 也回 fresh）。"""

    new_worksheet_id: str
    version_no: str
    status: str
    source_version_no: str
    revision_no: int
    content_hash: str | None = None
    layout_mode: Literal["carry", "fresh"]


class WiTextTranslationOut(BaseModel):
    """工時表列的作業名稱／子動作（中文原文）→ 英文（翻譯記憶，ADR-040 D4 V5）。

    `state`：missing＝待翻譯；machine＝機器翻譯、待覆核；unverified＝有英文但沒有覆核紀錄；stale＝覆核後又改了；
    reviewed＝已覆核。英文只供顯示，權威是中文；不進 TMU。"""

    source_text: str
    target_text: str | None
    state: Literal["missing", "machine", "unverified", "stale", "reviewed"]
    # 譯文的語言：中文原文 → en；英文原文（例：英文工單）→ zh（2026-12-17，ADR-040 D4 追記二）
    target_lang: Literal["en", "zh"] = "en"
