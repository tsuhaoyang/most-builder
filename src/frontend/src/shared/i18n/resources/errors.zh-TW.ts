// ADR-034 §C2 — 錯誤訊息 catalog（zh-TW）。
//
// key 結構 = `errors.<CODE>` 或 `errors.<CODE>.<resource>`（ADR-034 D4 命名規範）。
// 插值參數來自後端 error.detail 的結構化鍵（rule_set_code / id / action …），
// 走 i18next 預設 {{param}} 插值。
//
// I2（中文語意不得退化）：這裡的中文與後端既有 message 語意等價（後端 message
// 仍是 fallback，但正常路徑改由此 catalog 顯示）。
//
// 型別 ErrorCatalog 強制涵蓋 registry.py 全部 code——缺一個 typecheck 就紅。
import type { ErrorCatalog } from '../errorCodes'

const errorsZh: ErrorCatalog = {
  // ── 資源不存在（NOT_FOUND）：依 resource 分 key，插值用各自然鍵 ──────────
  NOT_FOUND: {
    // 通用：無 resource 時的最後手段
    default: '找不到資源',
    rule_set: '找不到規則版本：{{rule_set_code}}',
    option: '找不到字典選項：{{id}}',
    module: '找不到動作模組：{{module_id}}',
    module_version: '找不到模組版本：{{id}}',
    module_row: '找不到模組列：{{id}}',
    worksheet: '找不到這份工時表，可能已被移除或你沒有權限',  // ADR-047 5b：不存在與無權同一個 404，訊息不能區分
    project: '找不到專案：{{project_id}}',
    wi_set_item: '找不到 WI 專案項目：{{id}}',
    import: '找不到匯入批次：{{import_id}}',
    parse_job: '找不到解析作業：{{job_id}}',
    parse_run: '找不到解析紀錄：{{run_id}}',
    synonym: '找不到同義詞：{{synonym_id}}',
    motion_template: '找不到動作範本：{{id}}',
    app_user: '找不到使用者：{{id}}',
    vocab: '找不到工作詞彙：{{id}}',
  },
  // ── 權限（FORBIDDEN）：依 resource + action ────────────────────────────
  FORBIDDEN: {
    default: '權限不足，無法執行此操作',
    module: '權限不足，無法對動作模組執行「{{action}}」',
    worksheet: '權限不足，無法對工序表執行「{{action}}」',
    motion_template: '權限不足，無法對動作範本執行「{{action}}」',
  },
  UNAUTHORIZED: '尚未登入或身分驗證失敗',
  CSRF_REJECTED: '請求來源檢查未通過，請重新整理頁面後再試',
  USER_NOT_PROVISIONED: '尚未開通或已停用，請聯絡管理者',
  // ── 資源衝突（CONFLICT） ───────────────────────────────────────────────
  CONFLICT: {
    default: '資源衝突，操作無法完成',
    rule_set: '規則版本代碼已存在：{{rule_set_code}}',
    option: '字典選項衝突：{{id}}',
    project: '專案衝突：{{project_code}}',
    sku: '這個 SKU 代碼已經存在，請改用別的代碼',
    last_admin: '至少要保留一位啟用中的管理者，不能把最後一位降權或停用',
    cannot_remove_own_admin: '不能拿掉自己的管理者角色，請另一位管理者幫你調整',
    cannot_deactivate_self: '不能停用自己的帳號，請另一位管理者幫你調整',
  },
  VALIDATION_ERROR: '資料驗證失敗',
  BAD_REQUEST: '請求格式不正確',
  // ── 規則版本生命週期 / 完整性 ──────────────────────────────────────────
  VERSION_PUBLISHED: '此版本已發布，內容已凍結，無法再修改',
  TIME_SOURCE_IMMUTABLE: '時間來源已鎖定，無法變更',
  NO_ACTIVE_RULE_SET: '目前沒有啟用中的規則版本，請先啟用一個已發布版本',
  NO_DEFAULT_POLICY: '找不到預設政策設定',
  RULE_SET_ACTIVATE_CONFLICT: '啟用規則版本時發生衝突，請重新載入後再試',
  RULE_SET_INCOMPLETE: '規則版本內容不完整，無法發布',
  RULE_SET_NOT_RETIRED: '此規則版本尚未封存，無法執行此操作',
  RULE_SET_RETIRED: '此規則版本已封存，無法執行此操作',
  RULE_SET_ACTIVE: '此規則版本仍在啟用中，無法執行此操作',
  RULE_SET_NOT_DRAFT: '此規則版本非草稿狀態，無法編輯',
  RULE_SET_FROZEN: '此規則版本已凍結（已發布／認證），請先建立草稿版本再編輯',
  RULE_SET_IN_USE: '此規則版本已被既有資料引用，無法刪除',
  CERTIFIED_IMMUTABLE: '認證匯入版本不可直接修改，請以其內容建立草稿版本',
  EN_LABEL_NOT_UNIQUE: '英文標籤不可重複',
  EN_FIELD_NOT_WRITABLE: '此英文欄位目前不可寫入',
  // ── 動作模組發布驗證 ───────────────────────────────────────────────────
  EMPTY_ROWS: '至少需要一列動作，不可全部刪除',
  REORDER_INVALID: '重新排序的內容不正確',
  // ── 同義詞 / 字典 ──────────────────────────────────────────────────────
  SYNONYM_CONFLICT: '同義詞衝突：此別名已存在',
  SYNONYM_PRIORITY_COLLISION: '同義詞優先序衝突',
  OPTION_CODE_NOT_FOUND: '找不到字典選項代碼',
  // ── Level System 驗證 ──────────────────────────────────────────────────
  LEVEL_POLICY_MISMATCH: '這份工時表的工序關係規則和系統現行的不一致，請聯絡管理者',
  LEVEL_VALIDATION_FAILED: '工序關係有問題，不能核准。請到步驟 5「工序關係」看哪裡要改，改完按「儲存」再核准',
  LEVEL_VALIDATION_REQUIRED: '工序關係還沒整理好。請到步驟 5「工序關係」確認後按「儲存」，再回來核准',
  // ── 距離完成檢查（ADR-038 D6）──────────────────────────────────────────
  WORKSHEET_EMPTY: '工時表還沒有任何動作，不能核准。請先到步驟 2 輸入動作，並在步驟 4 寫入工時表',
  WORKSHEET_NOT_LATEST: '這不是該線別的最新版，只能核准最新版（目前最新是 {{latest_version_no}}）',
  DISTANCE_STATUS_MISSING: '有動作還沒標距離狀態，不能核准。請到步驟 4「距離」處理',
  DISTANCE_OUTDATED: '有列的距離和目前的工作站設置對不上（例如物件的區域、設置版本或預設治具改過，還沒重算），不能核准。請到步驟 4「距離」按「算距離」並套用，或看過後標「手動」',
  M_DISTANCE_RANGE: '這個動作的距離超過時間表的上限。請檢查是不是填錯；沒有填錯就交 IE 裁決',
  X_SECONDS_REQUIRED: '選了要填秒數的製程時間（X），秒數要大於 0',
  A_NEGATIVE: '距離或角度不能是負數',
  A_RETURN_COMPONENT: '返回只算伸手距離，不能填扭轉角度或腳步',
  // ── 候選物件（ADR-040 D2）────────────────────────────────────────────
  VOCAB_CANDIDATE_OTHER_SKU: '有列用到別的 SKU 的候選物件，請重新選擇物件',
  VOCAB_MERGE_INVALID: '只能把候選物件合併到相容類別的正式詞彙（零件與地點可互併；工具只併工具；手只併手）',
  VOCAB_CANDIDATE_NAME_TAKEN: '這個 SKU 已有同名的候選物件',
  VOCAB_CANDIDATE_IN_USE: '這個候選物件還有列在用，不能刪除；請改用合併',
  ROW_ID_TAKEN: '有新列的識別碼和別份工時表重複，請重新整理後再存檔',
  ZONE_NOT_IN_LAYOUT: '這個區域不在這份工時表使用的工作站設置裡，請重新整理後再選',
  ZONE_KIND_MISMATCH: '這個物件的類別不能歸到這種區域：零件只能歸拿料區、工具只能歸工具區，手不歸區',
  FIXTURE_ZONE_INVALID: '預設治具必須是這份工時表使用的工作站設置裡的治具區',
  VOCAB_KIND_ZONES_CONFLICT: '改成這個類別後有歸區不符，確認後才會清掉',
  VOCAB_KIND_USED_BY_FROZEN: '已核准的版本用到這個詞彙：不能改到或改離「工具」（會改變它們匯出給 LB 的結果）',
  VOCAB_KIND_FIELD_CONFLICT: '草稿裡有格位不能放這個類別（例：元件只能是零件），請先改那些列',
  LAYOUT_NOT_FOUND: '找不到這個工作站設置版本',
  NO_LAYOUT: '這個 SKU 還沒有工作站設置，請先在「工作站」步驟開 DSX 調整並按「擷取目前設置」',
  LAYOUT_SESSION_EXPIRED: 'DSX 的調整畫面已逾時或已關閉，請重新開啟',
  LAYOUT_MOVED: '這個 DSX 入口已搬到工時表底下，請重新整理頁面後再試',
  LAYOUT_SESSION_READ_ONLY: '這是唯讀的檢視畫面，不能存成新版本；要調整請改開「調整」',
  // ── 編輯區草稿（ADR-038 D3）────────────────────────────────────────────
  DRAFT_INCOMPLETE: '有草稿解析不完整，請先補齊再確認',
  ROWS_BLOCKED: '有列還有待處理的問題（未歸區、解析不完整或距離缺），請先處理再確認',
  DRAFT_STALE: '有草稿已過期，已退回待確認，請檢查後重新確認',
  // ── 區域與 DSX 座標（ADR-038 D5）────────────────────────────────────────
  DSX_DISABLED: 'DSX 整合未開啟',
  DSX_UNREACHABLE: 'DSX 無法連線',
  DSX_NOT_READY: 'DSX 座標尚未就緒，請先在 DSX 載入 3D 場景',
  ZONE_IN_USE: '還有物件歸在這個區域，請先取消歸區',
  DISTANCE_NOT_APPLICABLE: '有列的距離需 IE 裁決或算不出來，請人工填寫',
  DISTANCE_SUGGESTION_CHANGED: '距離建議已改變，請重新計算後再確認',
  // ── WI context / 工序表 ────────────────────────────────────────────────
  WI_CONTEXT_INVALID: 'WI 情境設定不正確',
  SIMO_PAIR_INVALID: 'SIMO 同動配對不正確',
  // ── WI-set 專案實例化 ──────────────────────────────────────────────────
  PROJECT_NOT_FOUND: '找不到專案',
  EMPTY_PROJECT: '專案內尚無任何 WI 項目',
  MANUAL_ITEM_UNSUPPORTED: '目前不支援手動項目',
  WI_TEMPLATE_NOT_FOUND: '找不到 WI 範本',
  INVALID_WI_TEMPLATE: 'WI 範本內容不正確',
  WI_TEMPLATE_UNPUBLISHED: 'WI 範本尚未發布',
  WI_TEMPLATE_RETIRED: 'WI 範本已封存',
  WI_TEMPLATE_VERSION_NOT_FOUND: '找不到 WI 範本版本',
  WORKSHEET_RULE_SET_NOT_FOUND: '找不到工序表使用的規則版本',
  VOCAB_REF_INVALID: '詞彙引用不正確',
  // ── i18n 覆核流程 ──────────────────────────────────────────────────────
  I18N_UNKNOWN_SCOPE_KEY: '未知的 i18n scope key',
  I18N_REVIEW_ROW_NOT_FOUND: '找不到覆核項目',
  I18N_REVIEW_TARGET_MISSING: '覆核譯文不可為空',
  I18N_REVIEW_TARGET_INVALID: '譯文只能用英文字母、數字與標點，不能含中文或特殊控制字元，也不能以 = + - @ 開頭',
  // ── 系統層級 ───────────────────────────────────────────────────────────
  RATE_LIMITED: '操作過於頻繁，請稍後再試',
  SERVICE_UNAVAILABLE: '服務暫時無法使用，請稍後再試',
  PAYLOAD_TOO_LARGE: '上傳內容過大',
  INTERNAL_ERROR: '系統內部錯誤，請稍後再試',
  // ── 明確前置圖（ADR-046）─────────────────────────────────────────────
  PRECEDENCE_CYCLE: '這些動作互相等待，繞成一圈了，請刪掉其中一條線',
  ATOMIC_CROSS_GROUP: 'atomic group 的動作必須都在同一個 group 裡',
  PRECEDENCE_ROW_UNKNOWN: '有線或 group 指到不在這份工時表的動作，請重新整理後再試',
  PRECEDENCE_GROUP_INVALID: 'group 設定不對：編號格式錯誤、編號重複，或同一個動作放進了兩個 group',
  // ── LB 投影匯出（ADR-035 WP8）────────────────────────────────────────
  LB_EXPORT_BLOCKED: 'LB 匯出被擋：{{count}} 個問題需先修正（詳見報告）',
  LB_WRITEBACK_CONTRACT_MISMATCH: '產線平衡回寫的契約版本不符，無法解讀（需 LB 端更新）',
  LB_UNREACHABLE: '連不到產線平衡系統，請確認服務與 DDM_LB_API_BASE_URL',
  LB_TIMEOUT: '產線平衡系統還在回應中或太慢，請稍後再試',
  LB_AUTH_REQUIRED: '產線平衡系統需要身分 header（X-User-Id／X-Plant-Code／X-Username），請設定 DDM_LB_AUTH_HEADERS',
  LB_NOT_CONFIGURED: '尚未設定產線平衡系統位址（DDM_LB_API_BASE_URL）',
}

export default errorsZh
