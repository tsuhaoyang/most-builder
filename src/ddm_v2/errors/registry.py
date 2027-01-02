"""Central error-code registry (ADR-034 §D3).

Single source of truth for the ~33 stable, machine-readable error codes that
travel in the ``{error: {code, message, detail}}`` envelope
(``schemas/common.py`` :class:`ErrorDetail`).

Governance (ADR-034 §3):
- **I3** — code strings are a *stable contract* (frontend i18n catalog keys,
  future third-party API). They MUST NOT be renamed; changes go through the
  additive-evolution path (ADR-011).

This module is *definition only*. Introducing it does not change any behaviour
and does not force every ``raise`` site to migrate to it immediately (that is
staged in ADR-034 phases A4/B). ``error_handlers.py`` uses these members in
place of literal strings so the handler layer references the single registry.

``ErrorCode`` subclasses ``str`` so members are drop-in compatible anywhere a
plain code string is expected (e.g. ``ErrorDetail(code=ErrorCode.NOT_FOUND)``
serialises to ``"NOT_FOUND"``).
"""

from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    """Stable, machine-readable error codes. String value == wire contract."""

    # --- Core envelope codes (produced by error_handlers.py) ---
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    CONFLICT = "CONFLICT"
    VERSION_PUBLISHED = "VERSION_PUBLISHED"
    TIME_SOURCE_IMMUTABLE = "TIME_SOURCE_IMMUTABLE"
    FORBIDDEN = "FORBIDDEN"
    UNAUTHORIZED = "UNAUTHORIZED"
    CSRF_REJECTED = "CSRF_REJECTED"  # ADR-048 D6
    USER_NOT_PROVISIONED = "USER_NOT_PROVISIONED"  # ADR-048 D8
    NO_ACTIVE_RULE_SET = "NO_ACTIVE_RULE_SET"
    NO_DEFAULT_POLICY = "NO_DEFAULT_POLICY"
    RULE_SET_ACTIVATE_CONFLICT = "RULE_SET_ACTIVATE_CONFLICT"
    INTERNAL_ERROR = "INTERNAL_ERROR"

    # --- Non-family HTTP status codes (ADR-034 §A4; additive, I3) ---
    RATE_LIMITED = "RATE_LIMITED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    BAD_REQUEST = "BAD_REQUEST"

    # --- Rule-set lifecycle / integrity codes (route + service layers) ---
    RULE_SET_INCOMPLETE = "RULE_SET_INCOMPLETE"
    RULE_SET_NOT_RETIRED = "RULE_SET_NOT_RETIRED"
    RULE_SET_RETIRED = "RULE_SET_RETIRED"
    RULE_SET_ACTIVE = "RULE_SET_ACTIVE"
    RULE_SET_NOT_DRAFT = "RULE_SET_NOT_DRAFT"
    RULE_SET_FROZEN = "RULE_SET_FROZEN"
    RULE_SET_IN_USE = "RULE_SET_IN_USE"
    CERTIFIED_IMMUTABLE = "CERTIFIED_IMMUTABLE"
    EN_LABEL_NOT_UNIQUE = "EN_LABEL_NOT_UNIQUE"
    EN_FIELD_NOT_WRITABLE = "EN_FIELD_NOT_WRITABLE"

    # --- Motion-module publish validation codes (ADR-034 §A4 batch 5; route+service explicit, I3) ---
    # 注意：SequenceError.code 為 engine 動態碼（I1，不常數化），故不在此登錄。
    EMPTY_ROWS = "EMPTY_ROWS"
    REORDER_INVALID = "REORDER_INVALID"

    # --- Synonyms / dictionary codes ---
    SYNONYM_CONFLICT = "SYNONYM_CONFLICT"
    SYNONYM_PRIORITY_COLLISION = "SYNONYM_PRIORITY_COLLISION"
    OPTION_CODE_NOT_FOUND = "OPTION_CODE_NOT_FOUND"

    # --- Level System validation codes ---
    LEVEL_POLICY_MISMATCH = "LEVEL_POLICY_MISMATCH"
    LEVEL_VALIDATION_FAILED = "LEVEL_VALIDATION_FAILED"
    LEVEL_VALIDATION_REQUIRED = "LEVEL_VALIDATION_REQUIRED"

    # --- 距離完成檢查（ADR-038 D6）---
    DISTANCE_STATUS_MISSING = "DISTANCE_STATUS_MISSING"  # 409：開啟檢查的工時表有列沒標距離狀態

    DISTANCE_OUTDATED = "DISTANCE_OUTDATED"  # 409：系統算出的距離和目前的區域對不上（區域搬動後沒有重算）

    # --- 版本流轉（守則 §1；BL-ENG-25）---
    WORKSHEET_NOT_LATEST = "WORKSHEET_NOT_LATEST"  # 409：只能核准同 SKU＋同線別的最新版
    WORKSHEET_EMPTY = "WORKSHEET_EMPTY"  # 409：工時表還沒有任何動作（列），不能核准

    # --- 候選物件（ADR-040 D2，V2）---
    VOCAB_CANDIDATE_OTHER_SKU = "VOCAB_CANDIDATE_OTHER_SKU"  # 422：列指到別的 SKU 的候選物件
    VOCAB_MERGE_INVALID = "VOCAB_MERGE_INVALID"              # 422：合併來源不是候選、目標不是相容類別的正式詞彙（零件↔地點；工具只併工具；手只併手）
    VOCAB_CANDIDATE_NAME_TAKEN = "VOCAB_CANDIDATE_NAME_TAKEN"  # 409：同 SKU 同類已有同名候選
    VOCAB_CANDIDATE_IN_USE = "VOCAB_CANDIDATE_IN_USE"          # 409：候選還有列在用，不能刪（請改用合併）
    VOCAB_KIND_ZONES_CONFLICT = "VOCAB_KIND_ZONES_CONFLICT"    # 409：改類別後有歸區與新類別不符，要確認清掉（ADR-043 D1）
    VOCAB_KIND_USED_BY_FROZEN = "VOCAB_KIND_USED_BY_FROZEN"    # 409：保留（2026-12-21 起改為另建新物件，不再回這個碼；ADR-011 不收窄）
    VOCAB_KIND_FIELD_CONFLICT = "VOCAB_KIND_FIELD_CONFLICT"    # 409：草稿裡有格位不能放這個類別（例：元件只能是零件）

    # --- 每列的處理紀錄（ADR-041 §3）---
    ROW_ID_TAKEN = "ROW_ID_TAKEN"  # 409：存檔的新列 id 已屬於別張工時表
    ZONE_NOT_IN_LAYOUT = "ZONE_NOT_IN_LAYOUT"  # 422：區域不屬於這份工時表釘住的設置版本（ADR-041 §3.5 修訂）
    ZONE_KIND_MISMATCH = "ZONE_KIND_MISMATCH"  # 422：物件類別不能歸到這種區域（零件只能拿料區、工具只能工具區、手不歸區；ADR-043 D1）
    FIXTURE_ZONE_INVALID = "FIXTURE_ZONE_INVALID"  # 422：預設治具不是這份工時表釘住設置版本裡的治具區（ADR-043 D2）
    LAYOUT_NOT_FOUND = "LAYOUT_NOT_FOUND"  # 404：設置版本不存在（或不屬於這份工時表版本；兩者對外同一回應）
    NO_LAYOUT = "NO_LAYOUT"  # 409：這份工時表還沒有任何工作站設置（先在步驟 1 開 DSX 調整並擷取）
    LAYOUT_SESSION_EXPIRED = "LAYOUT_SESSION_EXPIRED"  # 409：DSX 說這個 session 不存在或已逾時，請重新開啟
    LAYOUT_MOVED = "LAYOUT_MOVED"  # 410：SKU 範圍的 DSX session／擷取路徑已搬到 /worksheets/{id}/…（ADR-047 D5）
    LAYOUT_SESSION_READ_ONLY = "LAYOUT_SESSION_READ_ONLY"  # 409：唯讀（檢視歷史）的 session 不能存成新版本

    # --- 編輯區草稿（ADR-038 D3，W3）---
    ROWS_BLOCKED = "ROWS_BLOCKED"  # 409：有「擋下」的檢查（未歸區、解析不完整、距離缺），不能確認（ADR-041 §3.4）
    DRAFT_INCOMPLETE = "DRAFT_INCOMPLETE"  # 409：寫入當下的第二道檢查：解析出的草稿不完整且沒有人補過（一般由 ROWS_BLOCKED／parse_incomplete 先擋）
    DRAFT_STALE = "DRAFT_STALE"            # 409：草稿過期（規則版本改了／Excel 列變了），已退回待確認

    # --- 區域與 DSX 座標（ADR-038 D5，W7）---
    DSX_DISABLED = "DSX_DISABLED"          # 503：DSX 整合未開啟
    DSX_UNREACHABLE = "DSX_UNREACHABLE"    # 502：DSX 連不到、逾時或回應看不懂
    DSX_NOT_READY = "DSX_NOT_READY"        # 409：DSX 座標尚未就緒（3D 場景未載入）
    ZONE_IN_USE = "ZONE_IN_USE"            # 409：區域還有物件歸在它底下
    DISTANCE_NOT_APPLICABLE = "DISTANCE_NOT_APPLICABLE"          # 409：有格位需 IE 裁決或算不出來，不能直接套用
    DISTANCE_SUGGESTION_CHANGED = "DISTANCE_SUGGESTION_CHANGED"  # 409：重算結果和看到的不同，要重新算再確認

    # --- 明確前置圖（ADR-046）---
    PRECEDENCE_CYCLE = "PRECEDENCE_CYCLE"  # 422：前置線繞成一圈（互相等待）；detail.wi_row_ids＝環上的列
    ATOMIC_CROSS_GROUP = "ATOMIC_CROSS_GROUP"  # 422：atomic group 的成員不在它所屬的 group 裡
    PRECEDENCE_ROW_UNKNOWN = "PRECEDENCE_ROW_UNKNOWN"  # 422：線、group、atomic 指到不屬於這份工時表的列
    PRECEDENCE_GROUP_INVALID = "PRECEDENCE_GROUP_INVALID"  # 422：key 格式／編號不對、key 重複、或同一列屬於兩個 group／atomic

    # --- LB projection export (ADR-035 WP8) ---
    LB_EXPORT_BLOCKED = "LB_EXPORT_BLOCKED"

    # --- LB writeback consumption (ADR-036 B5) ---
    LB_WRITEBACK_CONTRACT_MISMATCH = "LB_WRITEBACK_CONTRACT_MISMATCH"  # 422：contract_version 非 lb-most-writeback-v1
    LB_UNREACHABLE = "LB_UNREACHABLE"                                  # 502：LB 連不到／5xx／非預期狀態
    LB_TIMEOUT = "LB_TIMEOUT"                                          # 504：LB 逾時（單次操作／總時限）
    LB_AUTH_REQUIRED = "LB_AUTH_REQUIRED"                              # 502：LB 回 401/403，缺身分 header（D1 追記）
    LB_NOT_CONFIGURED = "LB_NOT_CONFIGURED"                            # 503：DDM_LB_API_BASE_URL 未設

    # --- WI context / worksheet codes ---
    WI_CONTEXT_INVALID = "WI_CONTEXT_INVALID"
    SIMO_PAIR_INVALID = "SIMO_PAIR_INVALID"

    # --- WI-set project instantiation codes (ADR-034 §A4 batch 4; service explicit, I3) ---
    PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
    EMPTY_PROJECT = "EMPTY_PROJECT"
    MANUAL_ITEM_UNSUPPORTED = "MANUAL_ITEM_UNSUPPORTED"
    WI_TEMPLATE_NOT_FOUND = "WI_TEMPLATE_NOT_FOUND"
    INVALID_WI_TEMPLATE = "INVALID_WI_TEMPLATE"
    WI_TEMPLATE_UNPUBLISHED = "WI_TEMPLATE_UNPUBLISHED"
    WI_TEMPLATE_RETIRED = "WI_TEMPLATE_RETIRED"
    WI_TEMPLATE_VERSION_NOT_FOUND = "WI_TEMPLATE_VERSION_NOT_FOUND"
    WORKSHEET_RULE_SET_NOT_FOUND = "WORKSHEET_RULE_SET_NOT_FOUND"
    VOCAB_REF_INVALID = "VOCAB_REF_INVALID"

    # --- i18n review workflow codes ---
    I18N_UNKNOWN_SCOPE_KEY = "I18N_UNKNOWN_SCOPE_KEY"
    I18N_REVIEW_ROW_NOT_FOUND = "I18N_REVIEW_ROW_NOT_FOUND"
    I18N_REVIEW_TARGET_MISSING = "I18N_REVIEW_TARGET_MISSING"
    I18N_REVIEW_TARGET_INVALID = "I18N_REVIEW_TARGET_INVALID"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


__all__ = ["ErrorCode"]
