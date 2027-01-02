// ADR-034 §C2 — 錯誤碼列舉與 catalog 完整性機械保證。
//
// 此檔列出後端 registry.py 的**全部 ErrorCode**。TypeScript 型別約束確保
// en.ts / zh-TW.ts 的 `errors` key 與此列舉一致。缺 key 會讓 typecheck 紅，
// 多餘 key 也會（excess property check）。
//
// 新增後端錯誤碼時，必須在此新增成員，否則 typecheck 失敗。
// 這就是 ADR-034 §D6「前端 catalog key 與後端 registry 一致」的機械保證。

/** 後端 ErrorCode 列舉值（mirror of registry.py）。 */
export const ERROR_CODES = [
  // Core envelope codes
  'NOT_FOUND',
  'VALIDATION_ERROR',
  'CONFLICT',
  'VERSION_PUBLISHED',
  'TIME_SOURCE_IMMUTABLE',
  'FORBIDDEN',
  'UNAUTHORIZED',
  'CSRF_REJECTED',
  'USER_NOT_PROVISIONED',
  'NO_ACTIVE_RULE_SET',
  'NO_DEFAULT_POLICY',
  'RULE_SET_ACTIVATE_CONFLICT',
  'INTERNAL_ERROR',
  // Non-family HTTP status codes
  'RATE_LIMITED',
  'SERVICE_UNAVAILABLE',
  'PAYLOAD_TOO_LARGE',
  'BAD_REQUEST',
  // Rule-set lifecycle
  'RULE_SET_INCOMPLETE',
  'RULE_SET_NOT_RETIRED',
  'RULE_SET_RETIRED',
  'RULE_SET_ACTIVE',
  'RULE_SET_NOT_DRAFT',
  'RULE_SET_FROZEN',
  'RULE_SET_IN_USE',
  'CERTIFIED_IMMUTABLE',
  'EN_LABEL_NOT_UNIQUE',
  'EN_FIELD_NOT_WRITABLE',
  // Motion-module publish validation
  'EMPTY_ROWS',
  'REORDER_INVALID',
  // Synonyms / dictionary
  'SYNONYM_CONFLICT',
  'SYNONYM_PRIORITY_COLLISION',
  'OPTION_CODE_NOT_FOUND',
  // Level System
  'LEVEL_POLICY_MISMATCH',
  'LEVEL_VALIDATION_FAILED',
  'LEVEL_VALIDATION_REQUIRED',
  // 距離完成檢查（ADR-038 D6）
  'DISTANCE_STATUS_MISSING',
  'DISTANCE_OUTDATED',
  // 版本流轉（BL-ENG-25）
  'WORKSHEET_NOT_LATEST',
  'WORKSHEET_EMPTY',
  // 候選物件（ADR-040 D2）
  'VOCAB_CANDIDATE_OTHER_SKU',
  'VOCAB_MERGE_INVALID',
  'VOCAB_CANDIDATE_NAME_TAKEN',
  'VOCAB_CANDIDATE_IN_USE',
  'VOCAB_KIND_ZONES_CONFLICT',
  'VOCAB_KIND_USED_BY_FROZEN',
  'VOCAB_KIND_FIELD_CONFLICT',
  // 每列的處理紀錄（ADR-041）
  'ROW_ID_TAKEN',
  'ZONE_NOT_IN_LAYOUT',
  'ZONE_KIND_MISMATCH',
  'FIXTURE_ZONE_INVALID',
  'LAYOUT_NOT_FOUND',
  'NO_LAYOUT',
  'LAYOUT_SESSION_EXPIRED',
  'LAYOUT_MOVED',
  'LAYOUT_SESSION_READ_ONLY',
  // 編輯區草稿（ADR-038 D3）
  'DRAFT_INCOMPLETE',
  'ROWS_BLOCKED',
  'DRAFT_STALE',
  // 區域與 DSX 座標（ADR-038 D5）
  'DSX_DISABLED',
  'DSX_UNREACHABLE',
  'DSX_NOT_READY',
  'ZONE_IN_USE',
  'DISTANCE_NOT_APPLICABLE',
  'DISTANCE_SUGGESTION_CHANGED',
  // WI context / worksheet
  'WI_CONTEXT_INVALID',
  'SIMO_PAIR_INVALID',
  // WI-set project instantiation
  'PROJECT_NOT_FOUND',
  'EMPTY_PROJECT',
  'MANUAL_ITEM_UNSUPPORTED',
  'WI_TEMPLATE_NOT_FOUND',
  'INVALID_WI_TEMPLATE',
  'WI_TEMPLATE_UNPUBLISHED',
  'WI_TEMPLATE_RETIRED',
  'WI_TEMPLATE_VERSION_NOT_FOUND',
  'WORKSHEET_RULE_SET_NOT_FOUND',
  'VOCAB_REF_INVALID',
  // i18n review
  'I18N_UNKNOWN_SCOPE_KEY',
  'I18N_REVIEW_ROW_NOT_FOUND',
  'I18N_REVIEW_TARGET_MISSING',
  'I18N_REVIEW_TARGET_INVALID',
  // 明確前置圖（ADR-046）
  'PRECEDENCE_CYCLE',
  'ATOMIC_CROSS_GROUP',
  'PRECEDENCE_ROW_UNKNOWN',
  'PRECEDENCE_GROUP_INVALID',
  // LB projection export (ADR-035 WP8)
  'LB_EXPORT_BLOCKED',
  // LB writeback consumption (ADR-036)
  'LB_WRITEBACK_CONTRACT_MISMATCH',
  'LB_UNREACHABLE',
  'LB_TIMEOUT',
  'LB_AUTH_REQUIRED',
  'LB_NOT_CONFIGURED',
] as const

/** 引擎試算的錯誤碼（不在 registry.py，隨 422 帶出）中，畫面會直接顯示、有翻譯的。 */
export const ENGINE_CODES = ['M_DISTANCE_RANGE', 'X_SECONDS_REQUIRED', 'A_NEGATIVE', 'A_RETURN_COMPONENT'] as const

export type ErrorCode = (typeof ERROR_CODES)[number]

/**
 * 型別工具：確保 errors catalog 涵蓋所有 ErrorCode。
 *
 * - 每個 ErrorCode 都必須有對應的 key（值 = string 或 Record 都可以）。
 * - 不允許多餘 key。
 *
 * 使用方式：在 zh-TW.ts / en.ts 的 errors 區塊聲明為此型別，
 * 缺 key 或多 key 會讓 tsc 報錯。
 */
export type ErrorCatalog = {
  [K in ErrorCode | (typeof ENGINE_CODES)[number]]: string | Record<string, string>
}
