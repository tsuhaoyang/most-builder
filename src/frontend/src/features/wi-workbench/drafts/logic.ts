// 編輯區的純邏輯（無 React）：分組、計數、與工時表列的對應。e2e 直接 import 測。
import type { WiDraft, WiDraftContent } from './api'
import type { WorkRow } from './workRowsApi'
import type { Distances } from '../cycle'
import type { Row } from '../store'

export interface DraftGroup {
  key: string
  /** 作業名稱（同組第一列的 wi_group）；沒有時為 null，畫面顯示「未命名作業」 */
  name: string | null
  drafts: WiDraft[]
  pending: number
  confirmed: number
  committed: number
}

/** 依 group_key 分組；組的順序＝組內最早一列的 sort_order，組內依 order_in_group。 */
export function groupDrafts(drafts: WiDraft[]): DraftGroup[] {
  const byKey = new Map<string, WiDraft[]>()
  for (const d of [...drafts].sort((a, b) => a.sort_order - b.sort_order)) {
    const list = byKey.get(d.group_key)
    if (list) list.push(d)
    else byKey.set(d.group_key, [d])
  }
  return [...byKey.entries()].map(([key, list]) => {
    const sorted = list.sort((a, b) => a.order_in_group - b.order_in_group || a.sort_order - b.sort_order)
    const name = sorted.map(d => contentOf(d).wi_group).find(g => !!g) ?? null
    return {
      key,
      name,
      drafts: sorted,
      pending: sorted.filter(d => d.status === 'pending').length,
      confirmed: sorted.filter(d => d.status === 'confirmed').length,
      committed: sorted.filter(d => d.status === 'committed').length,
    }
  })
}

export function contentOf(d: WiDraft): WiDraftContent {
  return d.content as unknown as WiDraftContent
}

/**
 * 這個動作能不能標「此動作無距離」（ADR-049 D5／T4）。無距離＝真實的 A0（手不移動）：
 * CM 是原地動作可以標；GM 要有「到哪裡」才能標（缺目的地要先補，東西放在原位就把「到哪裡」選成和「從哪裡」一樣）。
 * 與後端 `row_checks.no_distance_invalid` 同一條規則（後端沒寫動作類型時當 GM）。
 */
export interface NoDistanceInput { seq?: string | null; to?: string | null }
export function canMarkNoDistance(r: NoDistanceInput): boolean {
  return r.seq === 'CM' || !!r.to
}

/**
 * 已寫入的列算不算「未標距離」：沒有距離狀態，或標了無距離但不合法（GM 缺「到哪裡」）。
 * 與後端 `distance_unmarked_clause`／核准 gate 同一條規則；步驟 4 計數、核准 blockers、距離表、工作台都用這個。
 * 註：`to` 只看有沒有值，不驗詞彙類別（「到手」與同治具端點是 IE 明確聲明，ADR-049 追記）。
 */
export function isDistanceUnmarked(r: { distanceStatus?: string | null; seq?: string | null; nv?: { to?: string | null } }): boolean {
  return !r.distanceStatus
    || (r.distanceStatus === 'not_applicable' && !canMarkNoDistance({ seq: r.seq, to: r.nv?.to }))
}

/** 草稿內容取出判斷「無距離」要的兩個欄位。 */
export function draftNoDistanceInput(d: WiDraft): NoDistanceInput {
  const c = d.content as { cycle?: { seq?: string | null } | null; to_vocab_id?: string | null }
  return { seq: c.cycle?.seq ?? null, to: c.to_vocab_id ?? null }
}

export interface DraftCounts { pending: number; confirmed: number; committed: number }

export function countDrafts(drafts: WiDraft[]): DraftCounts {
  return {
    pending: drafts.filter(d => d.status === 'pending').length,
    confirmed: drafts.filter(d => d.status === 'confirmed').length,
    committed: drafts.filter(d => d.status === 'committed').length,
  }
}

/** 解析時判定不完整（要人補齊才能確認）。後端以 cycle 是否被改過為準；這裡只用來顯示提示。 */
export function parsedIncomplete(d: WiDraft): boolean {
  const snap = d.parse_snapshot as { complete?: boolean } | null | undefined
  return !!snap && snap.complete === false
}

export function parseIssues(d: WiDraft): string[] {
  const snap = d.parse_snapshot as { issues?: unknown } | null | undefined
  return Array.isArray(snap?.issues) ? (snap!.issues as unknown[]).filter((x): x is string => typeof x === 'string') : []
}

export interface QuantityNote { excel: unknown; rule: string; applied: boolean; reason: string | null }

export interface KindMismatch { role: 'object' | 'component' | 'from' | 'to'; text: string; kind: string }

/** 解析時對到的物件類別不能放這一格（ADR-043：例「料盒」是地點，不能當目標物）→ 沒連詞彙。那一格人填過就不再顯示。 */
export function kindMismatches(d: WiDraft): KindMismatch[] {
  const snap = d.parse_snapshot as { kind_mismatch?: Record<string, { text?: string; kind?: string }> } | null | undefined
  const c = contentOf(d)
  const field = { object: 'object_vocab_id', component: 'component_vocab_id', from: 'from_vocab_id', to: 'to_vocab_id' } as const
  return Object.entries(snap?.kind_mismatch ?? {}).flatMap(([role, m]) => {
    const f = field[role as keyof typeof field]
    return f && !c[f] && m?.text ? [{ role: role as KindMismatch['role'], text: m.text, kind: m.kind ?? '' }] : []
  })
}

/**
 * Excel 數量的預填依據（ADR-037 D6；後端 parse_snapshot.quantity）。
 * 「未預填、請由 IE 指定」在人改過次數後不再顯示：沒預填的列解析時一律寫 1，所以現在不是 1 就是人改的（含按「採用」）。
 * 次數還是 1 時分不出「IE 看過，就是 1 次」與「還沒看」，照樣顯示。鎖附那一格設了重複也不顯示。
 * 同一句各列合計剛好等於 Excel 數量時照樣顯示：分不出是「N 個各一列」還是「再做一次」。
 */
export function quantityNote(d: WiDraft): QuantityNote | null {
  const snap = d.parse_snapshot as { quantity?: QuantityNote } | null | undefined
  const q = snap?.quantity
  if (!q || typeof q.rule !== 'string') return null
  if (q.applied) return q
  const done = (contentOf(d).frequency ?? 1) !== 1 || fixRepeat(d) > 1
  return done ? null : q
}

/** 預填之後次數又被改過：回目前的次數，文案要寫「原預填 …，已改為 …」；沒改過＝null。 */
export function quantityChangedTo(d: WiDraft, q: QuantityNote): number | null {
  const now = contentOf(d).frequency ?? 1
  return q.applied && now !== Number(q.excel) ? now : null
}

/** 標「無距離」清掉的距離（後端記在 `parse_snapshot.no_distance.was`）。 */
export function clearedByMark(d: WiDraft | null): Distances {
  const was = (d?.parse_snapshot as { no_distance?: { was?: unknown } | null } | null | undefined)?.no_distance?.was
  return was && typeof was === 'object' ? was as Distances : {}
}

/** 句子寫「一次拿 N 個 X」，卻沒有拿 X 的那一列（後端 `pick_missing`）。 */
export function pickMissingHint(issues: readonly IssueLike[]): { n: number; name: string | null; evidence: string } | null {
  const d = issues.find(x => x.code === 'pick_missing')?.detail as { n?: unknown; name?: unknown; evidence?: unknown } | undefined
  return typeof d?.n === 'number' ? { n: d.n, name: typeof d.name === 'string' ? d.name : null, evidence: String(d.evidence ?? '') } : null
}

/** 有寫到手、但這一列要人看一下的手別提示。 */
export const HAND_HINTS = ['hand_unclear', 'hand_differs'] as const
/** 名稱被切壞、那一格留空（後端 `name_fragment`）：{格: AI 給的片段}。 */
export function nameFragments(issues: readonly IssueLike[]): Array<[string, string]> {
  const d = (issues.find(x => x.code === 'name_fragment')?.detail ?? {}) as { fragments?: Record<string, unknown> }
  return Object.entries(d.fragments ?? {}).filter((e): e is [string, string] => typeof e[1] === 'string')
}

/** 鎖附那一格重複幾次；不是鎖附＝1。 */
const fixRepeat = (d: WiDraft): number => {
  const x = (contentOf(d).cycle as { x4?: { x_code?: string; repeat_count?: number | null } | null } | null | undefined)?.x4
  return x?.x_code === 'x_screw_fix' ? x.repeat_count ?? 1 : 1
}

export function wiGroupTruncated(d: WiDraft): boolean {
  const snap = d.parse_snapshot as { wi_group_truncated?: boolean } | null | undefined
  return !!snap?.wi_group_truncated
}

/** 草稿內容 → 顯示用的列（只為了沿用 useRowNarr 的預覽句；不進 store）。 */
export function draftAsRow(d: WiDraft): Row {
  const c = contentOf(d)
  const cycle = (c.cycle ?? {}) as { seq?: string }
  return {
    id: d.id,
    seq: cycle.seq === 'CM' ? 'CM' : 'GM',
    handCode: c.hand ?? '',
    freq: c.frequency ?? 1,
    simoGroup: '',
    nv: { obj: c.object_vocab_id ?? '', from: c.from_vocab_id ?? '', to: c.to_vocab_id ?? '',
      component: c.component_vocab_id ?? '' },
    toolVocab: c.tool_vocab_id ?? null,
    subActivity: c.sub_activity ?? null,
    keyParts: c.key_parts ?? null,
    narr: c.narrative ?? '',
    narrEn: null,
    wiGroup: c.wi_group ?? null,
    tmu: 0,
    seconds: 0,
    payload: c.cycle,
  }
}

/**
 * 這個 cycle 有沒有編輯器放不下的內容（改了格位再存就會被簡化）。編輯器只支援一個 M 分量、兩個 P 附加，
 * 沒有 M／I 的重複次數，也沒有任何一格的人工指定值（`manual_override`）。草稿與已寫入列的抽屜共用。
 */
export function editorWouldSimplify(cycle: unknown): boolean {
  type Slot = { m_components?: unknown[]; p_addon_codes?: unknown[]; repeat_count?: number | null; manual_override?: unknown } | null
  const c = (cycle ?? {}) as Record<string, Slot | undefined>
  return (c.m3?.m_components?.length ?? 0) > 1 || (c.p5?.p_addon_codes?.length ?? 0) > 2
    || (c.m3?.repeat_count ?? 1) > 1 || (c.i5?.repeat_count ?? 1) > 1
    || Object.values(c).some(s => s != null && typeof s === 'object' && s.manual_override != null)
}

/**
 * 比較兩個 cycle 是否相同（忽略 rule_set_code：寫入時一律換成工時表的版本；忽略鍵的順序，巢狀的格位內容也要比）。
 * 不可用 `JSON.stringify(x, 鍵陣列)` 排序：那個陣列會套到每一層，格位裡的值（g_code、repeat_count…）全被濾掉，只改格位會被當成沒改。
 */
export function sameCycle(a: unknown, b: unknown): boolean {
  const strip = (x: unknown) => {
    const { rule_set_code: _ignored, ...rest } = (x ?? {}) as Record<string, unknown>
    return JSON.stringify(rest, (_k, v: unknown) => (v && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([p], [q]) => (p < q ? -1 : 1))) : v))
  }
  return strip(a) === strip(b)
}

/**
 * 編輯器目前的內容 → 草稿內容（手動新增與「更新草稿」共用）。
 *
 * 編輯草稿時（`base`＋`baseRoundTrip`）：使用者沒動格位（編輯器產出＝原 cycle 載入編輯器後的產出），就**原封保留**
 * 草稿的 cycle——否則「只是打開再存」就會把 AI 的內容改成編輯器的形狀，也會讓後端的「沒人補過」判斷失效（W3）。
 * 格位改了才用編輯器的產出，敘述清空（後端寫入時依 cycle 重建）。
 */
export function editorContent(input: {
  cycle: unknown
  handCode: string
  freq: number
  nv: { obj: string; from: string; to: string; component?: string }
  wiGroup: string
  base?: WiDraftContent | null
  baseRoundTrip?: unknown
}): WiDraftContent {
  const base = input.base ?? null
  const unchanged = base != null && input.baseRoundTrip !== undefined && sameCycle(input.cycle, input.baseRoundTrip)
  const cycle = unchanged ? base!.cycle : input.cycle
  const vocabSame = base != null
    && (base.object_vocab_id ?? '') === (input.nv.obj || '')
    && (base.from_vocab_id ?? '') === (input.nv.from || '')
    && (base.to_vocab_id ?? '') === (input.nv.to || '')
    && (base.component_vocab_id ?? '') === (input.nv.component || '')
  return {
    ...(base ?? {}),
    hand: (['RH', 'LH', 'BH'].includes(input.handCode) ? input.handCode : null) as WiDraftContent['hand'],
    frequency: input.freq || 1,
    object_vocab_id: input.nv.obj || null,
    from_vocab_id: input.nv.from || null,
    to_vocab_id: input.nv.to || null,
    component_vocab_id: input.nv.component || null,
    wi_group: input.wiGroup.trim() || null,
    narrative: unchanged && vocabSame ? (base?.narrative ?? null) : null,
    cycle: cycle as WiDraftContent['cycle'],
  }
}

/** 寫入工時表後，哪些列的距離狀態從「已確認」被退回（W7b：改了距離輸入）。 */
export function resetDistanceRows(
  before: Array<{ id: string; distanceStatus?: string | null }>,
  after: Array<{ wi_row_id: string; distance_status?: string | null }>,
): string[] {
  const prev = new Map(before.map(r => [r.id, r.distanceStatus ?? null]))
  return after
    .filter(r => prev.get(r.wi_row_id) === 'confirmed' && (r.distance_status ?? null) === null)
    .map(r => r.wi_row_id)
}

/** 步驟 4 的一組：同一句原話拆出的連續列（沒有分組鍵的列各自成一組）。`rows` 只含目前看得到的列。 */
export interface WorkGroup {
  /** 分組鍵；沒有分組鍵的單列組用該列 id */
  key: string
  sourceText: string | null
  sourceRowNo: number | null
  rows: WorkRow[]
}

/**
 * 依 `source_group_key` 把**連續**的列歸成一組（順序維持列序）。分組以全部列計算，再只留看得到的列：
 * 篩選掉組內部分列時組仍在（只列看得到的列），整組都看不到才不出現。
 */
export function groupWorkRows(items: WorkRow[], visible: Set<string>): WorkGroup[] {
  const groups: WorkGroup[] = []
  let prevKey: string | null = null
  for (const r of items) {
    const k = r.source_group_key ?? null
    let g = groups[groups.length - 1]
    if (!(k !== null && k === prevKey && g)) {
      g = { key: k ?? r.id, sourceText: null, sourceRowNo: null, rows: [] }
      groups.push(g)
    }
    prevKey = k
    if (g.sourceText == null && r.source_text) g.sourceText = r.source_text
    if (g.sourceRowNo == null && r.source_row_no != null) g.sourceRowNo = r.source_row_no
    if (visible.has(r.id)) g.rows.push(r)
  }
  return groups.filter(g => g.rows.length > 0)
}

// ── 拆解備註（parse_snapshot.issues）：內部代碼不直接給人看 ──

/** 不顯示的備註：只是系統內部標記，對審核的人沒有資訊（例：ai_candidate_preview 每一列 AI 草稿都有；ai_unknown_code 另有專用提示）。 */
const HIDDEN_NOTES = new Set(['ai_candidate_preview', 'ai_unknown_code', 'ai_semantic_mismatch', 'ai_possible_duplicate',
  'repeat_suggestion', 'object_count'])
/** 有白話說明的備註（i18n：workbench.drafts.note.<代碼>）。代碼可能帶「:位置」尾巴（例 `text_invalid:object`），比對只看前面。 */
export const KNOWN_NOTES = [
  'no_motion_parsed', 'blank_from_import', 'cycle_invalid', 'ai_hand_hint_mismatch', 'ai_addon_truncated',
  'ai_source_no_evidence', 'ai_return_a_position', 'a_return_needs_review', 'text_invalid', 'text_truncated',
  'a_slot_invalid', 'p_slot_invalid', 'p_addon_invalid', 'p_addon_over_limit', 'unknown_fields_dropped',
  'magnitude_out_of_range', 'magnitude_estimate_unconfirmed', 'hand_invalid', 'seq_kind_invalid', 'slots_invalid',
  'motion_invalid',
] as const
const KNOWN_SET = new Set<string>(KNOWN_NOTES)

/** 備註代碼 → 要顯示的 i18n 鍵尾巴：隱藏的拿掉、已知的用自己、未知的一律「other」（其他備註）；去重、保持順序。 */
export function noteKeys(codes: readonly string[]): string[] {
  const out: string[] = []
  for (const raw of codes) {
    const base = raw.split(':')[0]
    if (HIDDEN_NOTES.has(base)) continue
    const key = KNOWN_SET.has(base) ? base : 'other'
    if (!out.includes(key)) out.push(key)
  }
  return out
}

// ── 列上的問題（後端讀取時算的檢查）──

export interface IssueLike { code: string; severity: string; field?: string | null; detail?: unknown }

/** 「確認時才會第一次計算」：後端 compute_stale 的 detail.reason＝never_computed（草稿有位置、但從沒算過）。舊版後端沒有 reason → 當成改過。 */
export function isNeverComputed(i: IssueLike): boolean {
  return i.code === 'compute_stale' && ((i.detail ?? {}) as { reason?: string }).reason === 'never_computed'
}

/** 資料算過、之後又改了（要重算）。從沒算過的不算。 */
export function isChangedAfterCompute(i: IssueLike): boolean {
  return i.code === 'compute_stale' && !isNeverComputed(i)
}

/**
 * 「建議看一下」的提示（ADR-049 D6、A4、2026-12-31 追記）：只提示、不擋確認（severity=hint）。什麼時候消失由後端決定
 * （前兩個＝人改過內容，repeat_suggestion＝人動過次數，object_count、pick_missing 與 multi_pickup＝看目前內容，name_fragment 與 hand_*＝那一欄）。要與後端 `row_checks.AI_REVIEW_CODES` 一致。
 */
export const AI_REVIEW_CODES = ['ai_semantic_mismatch', 'ai_possible_duplicate', 'repeat_suggestion', 'object_count', 'pick_missing', 'multi_pickup', 'name_fragment', 'hand_unclear', 'hand_differs'] as const

export function isAiReviewRow(r: { issues: readonly IssueLike[] }): boolean {
  return r.issues.some(i => (AI_REVIEW_CODES as readonly string[]).includes(i.code))
}

/** AI 選了原句沒有依據的代碼（例 m_teartape）；後端 `detail.codes` 只放 MOST 自己的代碼。 */
export function semanticMismatchCodes(issues: readonly IssueLike[]): string[] {
  const i = issues.find(x => x.code === 'ai_semantic_mismatch')
  const codes = ((i?.detail ?? {}) as { codes?: unknown }).codes
  return Array.isArray(codes) ? codes.filter((c): c is string => typeof c === 'string') : []
}

/** 「用工具鎖 N 顆」建議（ADR-049 A3／A4）：後端 `detail={n, slot, evidence}`；格式不對就當沒有。 */
export interface RepeatSuggestionHint { n: number; slot: 'x4'; evidence: string }
export function repeatSuggestionHint(issues: readonly IssueLike[]): RepeatSuggestionHint | null {
  const d = (issues.find(x => x.code === 'repeat_suggestion')?.detail ?? {}) as { n?: unknown; slot?: unknown; evidence?: unknown }
  return typeof d.n === 'number' && d.n >= 2 && d.slot === 'x4' ? { n: d.n, slot: 'x4', evidence: typeof d.evidence === 'string' ? d.evidence : '' } : null
}

/** 這一列的次數可能少算（後端 `object_count`）：說什麼（advice）、為什麼不能採用（reason）都由後端決定；格式不對就當沒有。 */
export interface ObjectCountHint {
  n: number | null; advice: string; reason: string | null; screw_fix: boolean; frequency: number; repeat: number; evidence: string[]
  /** 同一組（同物件、同動作、同一個從哪裡／到哪裡）有好幾列時：幾列、次數合計；只有一列就沒有。 */
  rows?: number; total?: number
  /** 句中這個數量說的是另一個物件：只影響措辭 */
  other_object?: boolean
}
export function objectCountHint(issues: readonly IssueLike[]): ObjectCountHint | null {
  const d = issues.find(x => x.code === 'object_count')?.detail as ObjectCountHint | undefined
  return d && typeof d.advice === 'string' && Array.isArray(d.evidence) ? d : null
}

/** 採用後還要請 IE 看一下的列：鎖附與認不出物件的；拿工具、別的物件不用。 */
export const needsLook = (r: { reason: string }): boolean => r.reason !== 'tool' && r.reason !== 'different_object'

/** 次數的顯示：去掉浮點誤差與多餘的 0；小於 0.01 的留兩位有效數字，不顯示成 0。 */
export const decimal = (n: number): string => String(Math.abs(n) < 0.01 ? Number(n.toPrecision(2)) : Math.round(n * 100) / 100)

type DraftContentLike = Record<string, unknown> & { cycle?: Record<string, unknown> | null }

/** 「採用」：把建議那一格（X＝鎖附）的 repeat_count 設成 N，並把「這一句做幾次」設回 1（兩者會相乘），其他不動；
 * 之後由後端引擎重算 TMU。那一格沒有 x_code 時原樣回傳。 */
export function adoptRepeatContent<T extends DraftContentLike>(content: T, hint: RepeatSuggestionHint): T {
  const cycle = (content.cycle ?? {}) as Record<string, unknown>
  const slot = (cycle[hint.slot] ?? {}) as Record<string, unknown>
  if (!slot.x_code) return content  // 那一格沒有選「鎖附」等動作代碼：沒東西可重複，原樣回傳
  return { ...content, frequency: 1, cycle: { ...cycle, [hint.slot]: { ...slot, repeat_count: hint.n } } }
}

/** 「這一句做 N 次」：只改 frequency（這一句做幾次）。 */
export function frequencyContent<T extends DraftContentLike>(content: T, n: number): T {
  return { ...content, frequency: n }
}

/** 這一句已有不同於 1（預設）也不同於要改成的 n 的次數：回傳它，按鈕文字要寫明會被改掉；否則 null。 */
export function replacedFrequency(content: DraftContentLike, n: number): number | null {
  const cur = content.frequency
  return typeof cur === 'number' && cur !== 1 && cur !== n ? cur : null
}

/** 畫面上要顯示成標籤的問題：從沒算過的不掛標籤（確認時系統會算，別讓每一列都掛藍標）。 */
export function visibleIssues<T extends IssueLike>(issues: readonly T[]): T[] {
  return issues.filter(i => !isNeverComputed(i))
}

/**
 * 這一列有沒有擋下的問題（severity=block），或草稿因規則／匯入列變動被退回（stale_reason）。「被擋下」篩選與被擋摘要用這個。
 * 比後端寬：summary.blocked_rows 與確認全部（confirm_all 的 ROWS_BLOCKED）只看草稿的 block 問題，不看 stale_reason，也不看已寫入的列。
 */
export function isBlockedRow(r: { issues: readonly IssueLike[]; stale_reason?: string | null }): boolean {
  return r.issues.some(i => i.severity === 'block') || !!r.stale_reason
}

/**
 * 這一列算不算「待處理」＝擋下確認的列（isBlockedRow），或有「建議看一下」提示的列（isAiReviewRow，只提示不擋）
 * （ADR-041 追記 2026-12-30）。「待處理」篩選與組標題徽章用這個。
 * 頁首數字用的是後端 summary.blocked_rows + review_rows，只數草稿的檢查結果；這裡還包含只有 stale_reason 的草稿，
 * 以及有 block 問題的已寫入列，所以篩選的列數可能比頁首多。
 */
export function isTodoRow(r: { issues: readonly IssueLike[]; stale_reason?: string | null }): boolean {
  return isBlockedRow(r) || isAiReviewRow(r)
}

// ── 確認全部被擋（409 ROWS_BLOCKED）的原因摘要 ──

export interface BlockedGroup { code: string; ids: string[] }
/** 擋下的代碼依畫面順序（先擋下後自動）：不認得的代碼排最後、歸成 other。 */
const BLOCK_ORDER = ['object_not_zoned', 'distance_missing', 'parse_incomplete', 'ai_unknown_code']

const blockBucket = (code: string) => (BLOCK_ORDER.includes(code) ? code : 'other')

/**
 * 依「現在重新載入的列」重算被擋摘要：已經不在表上、或這一組的問題已不再擋下的列移出該組，組空了就拿掉。
 * 問題在別處修好（例：到步驟 3 歸了區）後，摘要不會還說「有 N 列」。
 * 缺距離的列如果還等著重算，重算前不知道好了沒有：先留著（被擋時整筆復原，畫面上只剩「要重算」）；
 * 標「手動」的也要等：重算後還有系統清空或算不出來的格位時，後端會取消「手動」再擋一次（Howard 2027-01-01 裁決 Q4）。
 * 只有「此動作無距離」不算距離，標了就算處理（無效的無距離另有 distance_missing 擋下）。
 */
export function pruneBlockedGroups(
  groups: readonly BlockedGroup[],
  rows: ReadonlyArray<{ id: string; issues: readonly IssueLike[]; distance_status?: string | null }>,
): BlockedGroup[] {
  const byId = new Map(rows.map(r => [r.id, r]))
  return groups
    .map(g => ({ code: g.code, ids: g.ids.filter(id => {
      const r = byId.get(id)
      const waiting = g.code === 'distance_missing' && r?.distance_status !== 'not_applicable'
      return r?.issues.some(i => (i.severity === 'block' && blockBucket(i.code) === g.code) || (waiting && i.code === 'compute_stale'))
    }) }))
    .filter(g => g.ids.length > 0)
}

/** 409 `ROWS_BLOCKED` 的 rows[{row_id, codes}] → 依問題碼分組（一列有多個代碼會出現在多組）。 */
export function groupBlocked(rows: ReadonlyArray<{ row_id?: unknown; codes?: unknown }>): BlockedGroup[] {
  const by = new Map<string, string[]>()
  for (const r of rows) {
    if (typeof r.row_id !== 'string') continue
    const codes = Array.isArray(r.codes) ? r.codes.filter((c): c is string => typeof c === 'string') : []
    for (const c of codes.length ? codes : ['other']) {
      const k = blockBucket(c)
      const list = by.get(k) ?? []
      if (!list.includes(r.row_id)) list.push(r.row_id)
      by.set(k, list)
    }
  }
  const rank = (c: string) => (BLOCK_ORDER.includes(c) ? BLOCK_ORDER.indexOf(c) : BLOCK_ORDER.length)
  return [...by.entries()].map(([code, ids]) => ({ code, ids })).sort((a, b) => rank(a.code) - rank(b.code))
}
