"""v2 詞彙庫主數據 API 契約（FE-5）。

字串一律 strip——詞彙名是英文敘事的受詞來源（`most_engine/narrative_en._noun`），
存進一筆純空白的名字，Phase C 之後會在**讀取時**組句才爆（讀模組/版本/工作表 500），
毒源卻在 `work_vocab_items`，改被讀的那筆資料修不好。所以在入口擋掉：

- `name_zh`：strip 後不得為空 → 422。詞彙沒有中文名等於沒有名字，回退鏈也救不了。
- `name_en`：strip 後為空 → **正規化為 None**（不是 422）。「清掉英文名」是合法操作，
  `name_en or name_zh` 的回退鏈本來就吃 None。
- `external_code`：只 strip，空字串留給 route 的 `or None` 收（維持既有清空語意）。
"""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

# ADR-043 D1：零件／工具／地點／手。舊值（object、component、from、to）輸入時仍接受並換成新值（過渡一個版本，§5 第 5 項）；輸出只給新值
VocabKindOut = Literal["part", "tool", "place", "hand"]


def _canonical_kind(v: str) -> str:
    from ddm_v2.services.v2.vocab_kinds import canonical

    return canonical(v)


VocabKind = Literal["part", "tool", "place", "hand", "object", "component", "from", "to"]
VocabKindIn = Annotated[VocabKind, AfterValidator(_canonical_kind)]
CandidateSource = Literal["ai", "ai_inferred", "rule", "manual", "import"]
# 英文名的狀態（ADR-040 D4、ADR-032 D5／D6）：missing＝待翻譯；machine＝機器翻譯、待覆核；
# unverified＝有英文名但沒有覆核紀錄（人填或匯入），未覆核；stale＝覆核後中文或譯文又改了；reviewed＝已覆核
# original＝名稱原本是英文，英文名是原文、不是譯文（2026-12-17 起；英文覆核不審它）
NameEnState = Literal["missing", "machine", "unverified", "stale", "reviewed", "original"]


def _blank_to_none(v: str | None) -> str | None:
    return v or None


Stripped = Annotated[str, StringConstraints(strip_whitespace=True)]
NameZh = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
NameEn = Annotated[Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None,
                   AfterValidator(_blank_to_none)]


class VocabItemIn(BaseModel):
    kind: VocabKindIn
    name_zh: NameZh
    name_en: NameEn = None
    external_code: Stripped | None = None
    source_system: str = "local"
    site_id: uuid.UUID | None = None
    # ADR-040 D2：從工時表裡新增的物件先建成這個 SKU 的候選，核准時才進主數據
    candidate_sku_id: uuid.UUID | None = None


class VocabPatchIn(BaseModel):
    # 確認機器翻的中文名沒問題（不改字）。改中文名（值有變）也會清掉「機器翻譯、待覆核」；只改英文名不會。
    confirm_name_zh: bool = False
    # 改類別（ADR-043 D1）：候選 analyst 可改；正式詞彙限 approver 以上。改後有歸區不符新類別時要帶
    # clear_conflicting_zones=true 才清掉那些歸區，否則 409 VOCAB_KIND_ZONES_CONFLICT
    kind: VocabKindIn | None = None
    clear_conflicting_zones: bool = False
    name_zh: NameZh | None = None
    name_en: NameEn = None
    external_code: Stripped | None = None
    is_active: bool | None = None


class VocabItemOut(BaseModel):
    id: uuid.UUID
    kind: VocabKindOut
    name_zh: str
    name_en: str | None
    external_code: str | None
    source_system: str
    is_active: bool
    status: Literal["active", "candidate"] = "active"  # ADR-040 D2
    candidate_source: CandidateSource | None = None  # ai｜ai_inferred｜rule｜manual｜import；升格後保留
    name_en_state: NameEnState | None = None  # V5；None＝這個回應沒有算
    # 中文名是機器從英文原名翻的、待覆核（Howard 2026-12-17）；人改過或確認中文名後為 False
    name_zh_machine: bool = False


class CandidateSimilar(BaseModel):
    id: uuid.UUID
    name_zh: str
    name_en: str | None


class CandidateVocabOut(BaseModel):
    """工時表用到的候選物件（ADR-040 D2）。`similar`：名稱相近的正式詞彙，提示 IE 合併。"""

    id: uuid.UUID
    kind: VocabKindOut
    name_zh: str
    name_en: str | None
    candidate_source: CandidateSource | None
    name_en_state: NameEnState | None = None
    name_zh_machine: bool = False
    row_count: int        # 工時表列（核准時升格）
    draft_row_count: int  # 未寫入的編輯區草稿（寫入工時表後才算）
    similar: list[CandidateSimilar]


class CandidateMergeIn(BaseModel):
    into_vocab_id: uuid.UUID


class VocabTranslateIn(BaseModel):
    """補翻譯英文名：`ids` 指定這幾筆；`sku_id` ＝ 這個 SKU 的候選物件；都不給 ＝ 正式詞彙。兩者不可同時給。"""

    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=200)] | None = None
    sku_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_scope(self) -> "VocabTranslateIn":
        if self.ids is not None and self.sku_id is not None:
            raise ValueError("ids 與 sku_id 只能給一個")
        return self


class VocabTranslatedOut(BaseModel):
    id: uuid.UUID
    name_en: str
    name_zh: str | None = None  # 英文原名翻成中文時才有


class VocabTranslateSkippedOut(BaseModel):
    id: uuid.UUID
    # no_cjk：舊值（2026-12-17 起英文名改為翻成中文，不再回這個），保留以免既有呼叫端解析失敗（ADR-011）
    reason: Literal["changed", "invalid", "failed", "no_cjk", "excluded", "no_text", "zh_conflict"]


class VocabTranslateOut(BaseModel):
    """降級時 HTTP 仍是 200：`ai_error` 有值代表沒有（或只有部分）翻譯，資料維持待翻譯。"""

    translated: list[VocabTranslatedOut]
    skipped: list[VocabTranslateSkippedOut]
    remaining: int  # 還沒處理的筆數；大於 0 就再呼叫一次
    ai_error: str | None = None
