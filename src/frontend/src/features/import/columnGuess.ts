/**
 * Excel 匯入：依表頭文字猜欄位對應（純函式，無 React／網路依賴）。
 *
 * i18n-exempt-file[48]: 同義詞表與單位判斷是比對 Excel 表頭用的資料，不是 UI 文字
 *
 * 原則：只採「唯一命中」。一欄命中多個目標、一個目標命中多欄、或沒命中，一律留空不猜，
 * 讓使用者自己選；猜錯比沒猜更糟。「頻率」刻意不對應數量（語意不同）。
 */

/** 目標欄位 → 同義詞（寫成原文即可，比對前會用同一個規則正規化）。 */
export const COLUMN_SYNONYMS: Record<string, string[]> = {
  description: ['operation', 'description', 'work instruction', 'wi', 'step', '作業內容', '作業名稱', '工作內容', '動作', '描述'],
  seconds: ['time(s)', 'time', 'seconds', 'sec', '工時', '時間', '秒數'],
  quantity: ['qty', 'quantity', 'count', '數量', '次數', '週期', '件數'],
  hand: ['hand', '手', '左右手'],
  part_no: ['part no', 'p/n', 'pn', '料號', '品號'],
  wi_group: ['wi group', '作業群組'],
  element_class: ['element', 'class', 'element class', '類別'],
  notes: ['notes', 'remark', '備註'],
}

/** trim、NFKC（全形轉半形）、小寫、去掉空白與標點符號。 */
export function normalizeHeader(v: unknown): string {
  if (v === null || v === undefined) return ''
  return String(v).normalize('NFKC').toLowerCase().replace(/[\s\p{P}\p{S}]/gu, '')
}

// 同義詞正規化後的反查表：normalized → 目標欄位（同一個詞屬於多個目標時存成陣列）
const LOOKUP: Map<string, string[]> = (() => {
  const m = new Map<string, string[]>()
  for (const [field, words] of Object.entries(COLUMN_SYNONYMS)) {
    for (const w of words) {
      const k = normalizeHeader(w)
      const arr = m.get(k) ?? []
      if (!arr.includes(field)) arr.push(field)
      m.set(k, arr)
    }
  }
  return m
})()

/** 去掉括號內容，例：「Qty (pcs)」→「Qty」、「工時（秒）」→「工時」。 */
const stripBrackets = (v: string): string => v.normalize('NFKC').replace(/\([^)]*\)|\[[^\]]*\]/g, '')

/** 一個表頭格可能對到哪些目標欄位（完整文字與「去括號」兩種寫法的聯集）。 */
function fieldsHitBy(cell: unknown, targets: Set<string>): Set<string> {
  const hits = new Set<string>()
  if (cell === null || cell === undefined) return hits
  const raw = String(cell)
  for (const key of [normalizeHeader(raw), normalizeHeader(stripBrackets(raw))]) {
    if (!key) continue
    for (const f of LOOKUP.get(key) ?? []) if (targets.has(f)) hits.add(f)
  }
  return hits
}

/** 回傳 { 目標欄位: 欄索引 }；只含唯一命中的欄位。 */
export function guessColumnMap(headerCells: readonly unknown[], targetFields: readonly string[]): Record<string, number> {
  const targets = new Set(targetFields)
  const byField = new Map<string, number[]>()
  headerCells.forEach((cell, ci) => {
    const hits = fieldsHitBy(cell, targets)
    if (hits.size !== 1) return  // 沒命中、或同一欄命中多個目標 → 不猜
    const f = [...hits][0]
    byField.set(f, [...(byField.get(f) ?? []), ci])
  })
  const out: Record<string, number> = {}
  byField.forEach((cols, f) => { if (cols.length === 1) out[f] = cols[0] })  // 多欄命中同一目標 → 不猜
  return out
}

/** 由「工時欄」的表頭猜單位；只有單一明確線索才建議，否則回 null（保持原預設）。 */
export function guessTimeUnit(headerCell: unknown): 'sec' | 'min' | null {
  if (headerCell === null || headerCell === undefined) return null
  const s = String(headerCell).normalize('NFKC').toLowerCase()
  const sec = /\(\s*s\s*\)|秒|sec/.test(s)
  const min = /min|分/.test(s)
  if (sec === min) return null
  return sec ? 'sec' : 'min'
}
