// ADR-034 §C2 — 錯誤訊息 catalog（en）。
//
// key 結構 = `errors.<CODE>` 或 `errors.<CODE>.<resource>`（ADR-034 D4 命名規範）。
// 英文語序自然（如 "Rule set not found: {{rule_set_code}}"），非機器直譯中文。
// 走 i18next 預設 {{param}} 插值。
//
// 型別 ErrorCatalog 強制涵蓋 registry.py 全部 code——缺一個 typecheck 就紅。
import type { ErrorCatalog } from '../errorCodes'

const errorsEn: ErrorCatalog = {
  // ── Resource not found (NOT_FOUND) ──────────────────────────────────────
  NOT_FOUND: {
    default: 'Resource not found',
    rule_set: 'Rule set not found: {{rule_set_code}}',
    option: 'Dictionary option not found: {{id}}',
    module: 'Motion module not found: {{module_id}}',
    module_version: 'Module version not found: {{id}}',
    module_row: 'Module row not found: {{id}}',
    worksheet: 'This worksheet was not found. It may have been removed, or you may not have access to it.',  // ADR-047 5b: missing and forbidden share one 404
    project: 'Project not found: {{project_id}}',
    wi_set_item: 'WI project item not found: {{id}}',
    import: 'Import batch not found: {{import_id}}',
    parse_job: 'Parse job not found: {{job_id}}',
    parse_run: 'Parse run not found: {{run_id}}',
    synonym: 'Synonym not found: {{synonym_id}}',
    motion_template: 'Motion template not found: {{id}}',
    app_user: 'User not found: {{id}}',
    vocab: 'Work vocabulary not found: {{id}}',
  },
  // ── Permission (FORBIDDEN) ──────────────────────────────────────────────
  FORBIDDEN: {
    default: 'You do not have permission to perform this action',
    module: 'You do not have permission to {{action}} this motion module',
    worksheet: 'You do not have permission to {{action}} this worksheet',
    motion_template: 'You do not have permission to {{action}} this motion template',
  },
  UNAUTHORIZED: 'You are not signed in, or authentication failed',
  CSRF_REJECTED: 'The request origin check failed; reload the page and try again',
  USER_NOT_PROVISIONED: 'Your account is not activated or has been disabled; contact an administrator',
  // ── Conflict (CONFLICT) ─────────────────────────────────────────────────
  CONFLICT: {
    default: 'Resource conflict; the operation could not be completed',
    rule_set: 'Rule set code already exists: {{rule_set_code}}',
    option: 'Dictionary option conflict: {{id}}',
    project: 'Project conflict: {{project_code}}',
    sku: 'This SKU code already exists. Use a different code',
    last_admin: 'At least one active administrator must remain; you cannot demote or deactivate the last one',
    cannot_remove_own_admin: 'You cannot remove your own administrator role. Ask another administrator to change it',
    cannot_deactivate_self: 'You cannot deactivate your own account. Ask another administrator to do it',
  },
  VALIDATION_ERROR: 'Validation failed',
  BAD_REQUEST: 'The request is malformed',
  // ── Rule-set lifecycle / integrity ──────────────────────────────────────
  VERSION_PUBLISHED: 'This version is published and frozen; it can no longer be changed',
  TIME_SOURCE_IMMUTABLE: 'The time source is locked and cannot be changed',
  NO_ACTIVE_RULE_SET: 'There is no active rule set; activate a published version first',
  NO_DEFAULT_POLICY: 'No default policy is configured',
  RULE_SET_ACTIVATE_CONFLICT: 'A conflict occurred while activating the rule set; reload and try again',
  RULE_SET_INCOMPLETE: 'The rule set is incomplete and cannot be published',
  RULE_SET_NOT_RETIRED: 'This rule set is not archived, so this action is not allowed',
  RULE_SET_RETIRED: 'This rule set is archived, so this action is not allowed',
  RULE_SET_ACTIVE: 'This rule set is still active, so this action is not allowed',
  RULE_SET_NOT_DRAFT: 'This rule set is not a draft and cannot be edited',
  RULE_SET_FROZEN: 'This rule set is frozen (published/certified); create a draft version before editing',
  RULE_SET_IN_USE: 'This rule set is referenced by existing data and cannot be deleted',
  CERTIFIED_IMMUTABLE: 'A certified import cannot be edited directly; create a draft from its content',
  EN_LABEL_NOT_UNIQUE: 'The English label must be unique',
  EN_FIELD_NOT_WRITABLE: 'This English field is not writable right now',
  // ── Motion-module publish validation ────────────────────────────────────
  EMPTY_ROWS: 'At least one row is required; they cannot all be deleted',
  REORDER_INVALID: 'The reordering is invalid',
  // ── Synonyms / dictionary ───────────────────────────────────────────────
  SYNONYM_CONFLICT: 'Synonym conflict: this alias already exists',
  SYNONYM_PRIORITY_COLLISION: 'Synonym priority collision',
  OPTION_CODE_NOT_FOUND: 'Dictionary option code not found',
  // ── Level System validation ─────────────────────────────────────────────
  LEVEL_POLICY_MISMATCH: 'This worksheet uses different step-order rules from the current system. Contact an administrator',
  LEVEL_VALIDATION_FAILED: 'The step order has problems, so it cannot be approved. Go to step 5 "Process relations", fix them, press Save, then approve',
  LEVEL_VALIDATION_REQUIRED: 'The step order is not set up yet. Go to step 5 "Process relations", check it and press Save, then come back to approve',
  // ── Distance completeness check (ADR-038 D6) ────────────────────────────
  WORKSHEET_EMPTY: 'The worksheet has no actions yet, so it cannot be approved. Enter actions in step 2 and write them to the worksheet in step 4 first',
  WORKSHEET_NOT_LATEST: 'This is not the latest version of its line; only the latest ({{latest_version_no}}) can be approved',
  DISTANCE_STATUS_MISSING: 'Some actions have no distance status yet, so it cannot be approved. Go to step 4 "Distance" to fix them',
  DISTANCE_OUTDATED: 'Some rows keep a distance that no longer matches the current station layout (for example an object area, the layout version or the default fixture changed and the row was not recomputed), so it cannot be approved. In step 4 "Distance", press "Compute distances" and apply, or check the value and mark it "Manual"',
  M_DISTANCE_RANGE: 'The distance of this motion is beyond the limit of the time table. Check whether it was entered wrongly; if it is right, ask the IE to decide',
  X_SECONDS_REQUIRED: 'The selected process time (X) needs its seconds, above 0',
  A_NEGATIVE: 'A distance or an angle cannot be negative',
  A_RETURN_COMPONENT: 'The return only counts the reach distance; it cannot have a twist angle or steps',
  // ── Candidate objects (ADR-040 D2) ──────────────────────────────────────
  VOCAB_CANDIDATE_OTHER_SKU: 'A row uses a candidate object from another SKU; pick the object again',
  VOCAB_MERGE_INVALID: 'A candidate can only be merged into an approved term of a compatible kind (parts and places with each other; tools only with tools; hands only with hands)',
  VOCAB_CANDIDATE_NAME_TAKEN: 'This SKU already has a candidate object with that name',
  VOCAB_CANDIDATE_IN_USE: 'This candidate object is still used by rows and cannot be deleted; merge it instead',
  ROW_ID_TAKEN: 'A new row has an id already used by another worksheet; reload and save again',
  ZONE_NOT_IN_LAYOUT: 'This zone is not in the station layout this worksheet uses; reload and pick again',
  ZONE_KIND_MISMATCH: 'This kind of object cannot go to that zone: parts go only to a pick zone, tools only to a tool zone, and hands have no zone',
  FIXTURE_ZONE_INVALID: 'The default fixture must be a fixture zone in the station layout this worksheet uses',
  VOCAB_KIND_ZONES_CONFLICT: 'Some zone assignments no longer fit this kind; confirm to clear them',
  VOCAB_KIND_USED_BY_FROZEN: 'Approved versions use this term, so it cannot change to or from "Tool" (their LB export would change)',
  VOCAB_KIND_FIELD_CONFLICT: 'Some draft fields cannot hold this kind (for example, a component must be a part); change those rows first',
  LAYOUT_NOT_FOUND: 'Station layout version not found',
  NO_LAYOUT: 'This SKU has no station layout yet; open DSX in the Station step, adjust it and press "Capture current layout"',
  LAYOUT_SESSION_EXPIRED: 'The DSX session has expired or was closed; open it again',
  LAYOUT_MOVED: 'This DSX endpoint moved under the worksheet; reload the page and try again',
  LAYOUT_SESSION_READ_ONLY: 'This is a read-only view and cannot be saved as a new version; open "Adjust" to change the layout',
  // ── Workspace drafts (ADR-038 D3) ───────────────────────────────────────
  DRAFT_INCOMPLETE: 'Some drafts were parsed incompletely; fill them in before confirming',
  ROWS_BLOCKED: 'Some rows still have problems to fix (objects not zoned, incomplete parse or missing distance); fix them before confirming',
  DRAFT_STALE: 'Some drafts are out of date and were moved back to pending; review and confirm them again',
  // ── Zones and DSX coordinates (ADR-038 D5) ──────────────────────────────
  DSX_DISABLED: 'DSX integration is turned off',
  DSX_UNREACHABLE: 'Cannot reach DSX',
  DSX_NOT_READY: 'DSX coordinates are not ready yet; load the 3D scene in DSX first',
  ZONE_IN_USE: 'Objects are still assigned to this zone; unassign them first',
  DISTANCE_NOT_APPLICABLE: 'Some rows need an IE decision or have no computable distance; fill them in manually',
  DISTANCE_SUGGESTION_CHANGED: 'The distance suggestions have changed; recompute and confirm again',
  // ── WI context / worksheet ──────────────────────────────────────────────
  WI_CONTEXT_INVALID: 'The WI context is invalid',
  SIMO_PAIR_INVALID: 'The SIMO pairing is invalid',
  // ── WI-set project instantiation ────────────────────────────────────────
  PROJECT_NOT_FOUND: 'Project not found',
  EMPTY_PROJECT: 'The project has no WI items yet',
  MANUAL_ITEM_UNSUPPORTED: 'Manual items are not supported',
  WI_TEMPLATE_NOT_FOUND: 'WI template not found',
  INVALID_WI_TEMPLATE: 'The WI template is invalid',
  WI_TEMPLATE_UNPUBLISHED: 'The WI template is not published yet',
  WI_TEMPLATE_RETIRED: 'The WI template is archived',
  WI_TEMPLATE_VERSION_NOT_FOUND: 'WI template version not found',
  WORKSHEET_RULE_SET_NOT_FOUND: 'The rule set used by the worksheet was not found',
  VOCAB_REF_INVALID: 'The vocabulary reference is invalid',
  // ── i18n review workflow ────────────────────────────────────────────────
  I18N_UNKNOWN_SCOPE_KEY: 'Unknown i18n scope key',
  I18N_REVIEW_ROW_NOT_FOUND: 'Review item not found',
  I18N_REVIEW_TARGET_MISSING: 'The reviewed translation cannot be blank',
  I18N_REVIEW_TARGET_INVALID: 'The translation may only use Latin letters, digits and punctuation, with no Chinese or control characters, and may not start with = + - @',
  // ── System level ────────────────────────────────────────────────────────
  RATE_LIMITED: 'Too many requests; please try again later',
  SERVICE_UNAVAILABLE: 'The service is temporarily unavailable; please try again later',
  PAYLOAD_TOO_LARGE: 'The uploaded content is too large',
  INTERNAL_ERROR: 'An internal error occurred; please try again later',
  // ── Explicit precedence graph (ADR-046) ──────────────────────────────────
  PRECEDENCE_CYCLE: 'These steps wait for each other in a loop; remove one of the lines',
  ATOMIC_CROSS_GROUP: 'An atomic group can only contain steps from one group',
  PRECEDENCE_ROW_UNKNOWN: 'A line or group refers to a step that is not in this worksheet; reload and try again',
  PRECEDENCE_GROUP_INVALID: 'Invalid group: wrong key format, duplicate key, or a step placed in two groups',
  // ── LB projection export (ADR-035 WP8) ──────────────────────────────────
  LB_EXPORT_BLOCKED: 'LB export blocked: {{count}} issue(s) must be fixed first (see report)',
  LB_WRITEBACK_CONTRACT_MISMATCH: 'Line-balancing writeback contract version mismatch; cannot read (LB update needed)',
  LB_UNREACHABLE: 'Cannot reach the line-balancing system; check the service and DDM_LB_API_BASE_URL',
  LB_TIMEOUT: 'The line-balancing system is still responding or too slow; please retry later',
  LB_AUTH_REQUIRED: 'The line-balancing system requires identity headers (X-User-Id / X-Plant-Code / X-Username); set DDM_LB_AUTH_HEADERS',
  LB_NOT_CONFIGURED: 'Line-balancing system address not configured (DDM_LB_API_BASE_URL)',
}

export default errorsEn
