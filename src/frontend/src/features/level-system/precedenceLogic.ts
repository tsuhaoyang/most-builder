// ADR-046：工序關係（明確前置圖）的純邏輯。不碰 React／store／網路，e2e 純邏輯 spec 直接 import。
// 語意：edge {pred,row}＝「pred 做完才能做 row」。group＝cub（同站），atomic＝wcub（同一人一口氣做完，必須在同一個 group 內）。
// 前端只擋兩件事（與後端一致）：環、atomic 成員不在同一個 group。不自動連線、不提示多餘線。

export interface Edge { pred: string; row: string }
export interface PModel {
  edges: Edge[]
  /** rowId → 'cubN' */
  groupOf: Record<string, string>
  /** rowId → 'wcubN' */
  atomicOf: Record<string, string>
}
export interface Pos { x: number; y: number }
export type Layout = Record<string, Pos>
export interface Snapshot { model: PModel; layout: Layout }

export const emptyModel = (): PModel => ({ edges: [], groupOf: {}, atomicOf: {} })

// ── 後端保留區：編號 1..8999（9000 起是匯出合成 group）──
export const MAX_KEY_NO = 8999

// ── 畫面尺寸（SVG 座標）──
export const CW = 240   // 卡片寬
export const RH = 40    // 一個動作高
export const HH = 26    // group 標題高
export const PAD = 6
export const GAP = 16
export const COL_GAP = 90

export const edgeKey = (e: Edge): string => `${e.pred}>${e.row}`
export const looseKey = (id: string): string => `row:${id}`
const keyNo = (k: string): number => Number(/(\d+)$/.exec(k)?.[1] ?? 0)

export const clone = (m: PModel): PModel => ({
  edges: m.edges.map(e => ({ ...e })), groupOf: { ...m.groupOf }, atomicOf: { ...m.atomicOf },
})

/** 穩定字串（排序後）：用來判斷有沒有未存檔修改。位置不算。 */
export function canon(m: PModel): string {
  const e = m.edges.map(edgeKey).sort()
  const g = Object.entries(m.groupOf).sort(([a], [b]) => (a < b ? -1 : 1))
  const a = Object.entries(m.atomicOf).sort(([x], [y]) => (x < y ? -1 : 1))
  return JSON.stringify([e, g, a])
}

// ── 線 ──
export const predsOf = (m: PModel, id: string): string[] => m.edges.filter(e => e.row === id).map(e => e.pred)
export const succsOf = (m: PModel, id: string): string[] => m.edges.filter(e => e.pred === id).map(e => e.row)

function succMap(m: PModel): Map<string, string[]> {
  const s = new Map<string, string[]>()
  for (const e of m.edges) {
    const l = s.get(e.pred)
    if (l) l.push(e.row); else s.set(e.pred, [e.row])
  }
  return s
}

/** from 做完才能做 to（沿著線走得到）。from===to 也算（用來擋自己連自己）。 */
export function reach(m: PModel, from: string, to: string): boolean {
  if (from === to) return true
  const s = succMap(m)
  const stack = [from]
  const seen = new Set<string>()
  while (stack.length) {
    const x = stack.pop()!
    if (x === to) return true
    if (seen.has(x)) continue
    seen.add(x)
    for (const n of s.get(x) ?? []) stack.push(n)
  }
  return false
}

/** 接上 pred→row 會不會互相等待。 */
export const wouldCycle = (m: PModel, pred: string, row: string): boolean => pred === row || reach(m, row, pred)

export type AddEdgeResult =
  | { ok: true; model: PModel }
  | { ok: false; reason: 'self' | 'dup' | 'cycle' }

export function addEdge(m: PModel, pred: string, row: string): AddEdgeResult {
  if (pred === row) return { ok: false, reason: 'self' }
  if (m.edges.some(e => e.pred === pred && e.row === row)) return { ok: false, reason: 'dup' }
  if (reach(m, row, pred)) return { ok: false, reason: 'cycle' }
  const n = clone(m)
  n.edges.push({ pred, row })
  return { ok: true, model: n }
}

export function removeEdge(m: PModel, pred: string, row: string): PModel {
  const n = clone(m)
  n.edges = n.edges.filter(e => !(e.pred === pred && e.row === row))
  return n
}

/** 前面所有（直接＋間接）要先做完的動作／後面所有等它的動作；選取動作時高亮用。 */
export function lineage(m: PModel, id: string): { before: Set<string>; after: Set<string> } {
  const walk = (next: (x: string) => string[]): Set<string> => {
    const out = new Set<string>()
    const stack = [id]
    while (stack.length) {
      for (const n of next(stack.pop()!)) if (!out.has(n) && n !== id) { out.add(n); stack.push(n) }
    }
    return out
  }
  return { before: walk(x => predsOf(m, x)), after: walk(x => succsOf(m, x)) }
}

/** 位於環上的動作（強連通分量大小 ≥2 的節點）。沒有環回空陣列。與後端 PRECEDENCE_CYCLE 的 wi_row_ids 同義。 */
export function cycleRows(m: PModel): string[] {
  const s = succMap(m)
  const nodes = new Set<string>()
  m.edges.forEach(e => { nodes.add(e.pred); nodes.add(e.row) })
  // Tarjan（迭代版：避免上百個動作時遞迴過深）
  let idx = 0
  const index = new Map<string, number>(); const low = new Map<string, number>()
  const onStack = new Set<string>(); const st: string[] = []
  const out: string[] = []
  for (const root of nodes) {
    if (index.has(root)) continue
    const work: Array<{ v: string; i: number }> = [{ v: root, i: 0 }]
    index.set(root, idx); low.set(root, idx); idx++; st.push(root); onStack.add(root)
    while (work.length) {
      const f = work[work.length - 1]
      const ns = s.get(f.v) ?? []
      if (f.i < ns.length) {
        const w = ns[f.i++]
        if (!index.has(w)) {
          index.set(w, idx); low.set(w, idx); idx++; st.push(w); onStack.add(w)
          work.push({ v: w, i: 0 })
        } else if (onStack.has(w)) low.set(f.v, Math.min(low.get(f.v)!, index.get(w)!))
      } else {
        work.pop()
        if (work.length) { const p = work[work.length - 1].v; low.set(p, Math.min(low.get(p)!, low.get(f.v)!)) }
        if (low.get(f.v) === index.get(f.v)) {
          const comp: string[] = []
          let w: string
          do { w = st.pop()!; onStack.delete(w); comp.push(w) } while (w !== f.v)
          if (comp.length > 1) out.push(...comp)
        }
      }
    }
  }
  return out
}

// ── group / atomic ──
/** 目前用到的 group／atomic 編號中，最小的未用編號；用完（>8999）回 null。 */
export function nextKey(prefix: 'cub' | 'wcub', used: Iterable<string>): string | null {
  const u = new Set<number>()
  for (const k of used) if (k.startsWith(prefix)) u.add(keyNo(k))
  for (let n = 1; n <= MAX_KEY_NO; n++) if (!u.has(n)) return `${prefix}${n}`
  return null
}

export const groupKeys = (m: PModel): string[] =>
  [...new Set(Object.values(m.groupOf))].sort((a, b) => keyNo(a) - keyNo(b))
export const atomicKeys = (m: PModel): string[] =>
  [...new Set(Object.values(m.atomicOf))].sort((a, b) => keyNo(a) - keyNo(b))

/** group 的成員，依 order（工時表列序）排；同一個 atomic 的排在一起。 */
export function membersOf(m: PModel, order: string[], gkey: string): string[] {
  const ms = order.filter(id => m.groupOf[id] === gkey)
  const firstOf = (a: string): number => ms.findIndex(x => m.atomicOf[x] === a)
  const key = (id: string): number => (m.atomicOf[id] ? firstOf(m.atomicOf[id]) : ms.indexOf(id))
  return [...ms].sort((a, b) => key(a) - key(b) || ms.indexOf(a) - ms.indexOf(b))
}

/** atomic 只剩空殼的清理：atomicOf 以成員為準，沒有成員就沒有 atomic，所以這裡只需丟掉不存在的列。 */
export function prune(m: PModel, validIds: Set<string>): PModel {
  const n = clone(m)
  n.edges = n.edges.filter(e => validIds.has(e.pred) && validIds.has(e.row))
  for (const id of Object.keys(n.groupOf)) if (!validIds.has(id)) delete n.groupOf[id]
  for (const id of Object.keys(n.atomicOf)) if (!validIds.has(id)) delete n.atomicOf[id]
  return n
}

export type MakeGroupResult =
  | { ok: true; model: PModel; key: string }
  | { ok: false; reason: 'empty' | 'no_key' }

/** 建 group：勾選的動作全放進新 group。原本的 atomic 成員資格若跨出原 group 就解除。 */
export function makeGroup(m: PModel, ids: string[]): MakeGroupResult {
  if (!ids.length) return { ok: false, reason: 'empty' }
  const key = nextKey('cub', Object.values(m.groupOf))
  if (!key) return { ok: false, reason: 'no_key' }
  const n = clone(m)
  for (const id of ids) { n.groupOf[id] = key; delete n.atomicOf[id] }
  return { ok: true, model: n, key }
}

export type MakeAtomicResult =
  | { ok: true; model: PModel; key: string }
  | { ok: false; reason: 'too_few' | 'no_group' | 'cross_group' | 'no_key' }

/** 建 atomic：至少 2 個，而且都已在同一個 group。 */
export function makeAtomic(m: PModel, ids: string[]): MakeAtomicResult {
  if (ids.length < 2) return { ok: false, reason: 'too_few' }
  const gs = new Set(ids.map(id => m.groupOf[id] ?? ''))
  if (gs.has('')) return { ok: false, reason: 'no_group' }
  if (gs.size > 1) return { ok: false, reason: 'cross_group' }
  const key = nextKey('wcub', Object.values(m.atomicOf))
  if (!key) return { ok: false, reason: 'no_key' }
  const n = clone(m)
  for (const id of ids) n.atomicOf[id] = key
  return { ok: true, model: n, key }
}

/** 移出 group（同時移出 atomic：atomic 必須在 group 內）。 */
export function removeFromGroup(m: PModel, ids: string[]): PModel {
  const n = clone(m)
  for (const id of ids) { delete n.groupOf[id]; delete n.atomicOf[id] }
  return n
}

export function removeFromAtomic(m: PModel, ids: string[]): PModel {
  const n = clone(m)
  for (const id of ids) delete n.atomicOf[id]
  return n
}

export function dissolveGroup(m: PModel, gkey: string): PModel {
  return removeFromGroup(m, Object.keys(m.groupOf).filter(id => m.groupOf[id] === gkey))
}

/** 與後端一致的檢查：atomic 的成員必須都在同一個 group（沒有 group 也算違規）。回傳違規 atomic 的 key。 */
export function atomicViolations(m: PModel): string[] {
  const byA = new Map<string, Set<string>>()
  for (const [id, a] of Object.entries(m.atomicOf)) {
    const s = byA.get(a) ?? new Set<string>()
    s.add(m.groupOf[id] ?? '')
    byA.set(a, s)
  }
  return [...byA].filter(([, gs]) => gs.size > 1 || gs.has('')).map(([a]) => a)
}

export interface Stats { edges: number; groups: number; atomics: number; isolated: number; ungrouped: number }
export function stats(m: PModel, ids: string[]): Stats {
  const touched = new Set<string>()
  m.edges.forEach(e => { touched.add(e.pred); touched.add(e.row) })
  return {
    edges: m.edges.length, groups: groupKeys(m).length, atomics: atomicKeys(m).length,
    isolated: ids.filter(id => !touched.has(id)).length,
    ungrouped: ids.filter(id => !m.groupOf[id]).length,
  }
}

/** 以最長路徑算每個動作的「第幾層」（沒有前置＝0）。產線視角用；有環時環上的動作歸 0。 */
export function depthOf(m: PModel, ids: string[]): Record<string, number> {
  const cyc = new Set(cycleRows(m))
  const depth: Record<string, number> = {}
  const visiting = new Set<string>()
  const go = (id: string): number => {
    if (id in depth) return depth[id]
    if (cyc.has(id) || visiting.has(id)) { depth[id] = 0; return 0 }
    visiting.add(id)
    let d = 0
    for (const p of predsOf(m, id)) if (!cyc.has(p)) d = Math.max(d, go(p) + 1)
    visiting.delete(id)
    depth[id] = d
    return d
  }
  ids.forEach(go)
  return depth
}

// ── 卡片與位置 ──
export interface Card { key: string; gkey: string | null; ids: string[] }

/** 卡片＝group（含成員）或沒有 group 的單一動作。順序：依第一個成員在工時表的位置。 */
export function cardsOf(m: PModel, order: string[]): Card[] {
  const pos = new Map(order.map((id, i) => [id, i]))
  const cs: Array<Card & { first: number }> = []
  for (const g of groupKeys(m)) {
    const ids = membersOf(m, order, g)
    cs.push({ key: g, gkey: g, ids, first: Math.min(...ids.map(i => pos.get(i) ?? 1e9)) })
  }
  for (const id of order) if (!m.groupOf[id]) cs.push({ key: looseKey(id), gkey: null, ids: [id], first: pos.get(id) ?? 1e9 })
  return cs.sort((a, b) => a.first - b.first).map(({ first: _f, ...c }) => c)
}

export const cardHeight = (c: Card): number => (c.gkey ? HH + c.ids.length * RH + PAD * 2 : RH)

interface Rect { x: number; y: number; w: number; h: number }
const overlap = (a: Rect, b: Rect, m = 12): boolean =>
  a.x < b.x + b.w + m && b.x < a.x + a.w + m && a.y < b.y + b.h + m && b.y < a.y + a.h + m

/** 找一個不壓到別人的位置：先試 hint，再由左而右、由上而下掃。其他卡片完全不動。 */
export function placeFree(occupied: Rect[], h: number, hint?: Pos): Pos {
  const free = (p: Pos): boolean => !occupied.some(o => overlap({ x: p.x, y: p.y, w: CW, h }, o))
  if (hint && free(hint)) return hint
  const maxY = Math.max(0, ...occupied.map(o => o.y + o.h))
  const maxX = Math.max(0, ...occupied.map(o => o.x))
  for (let x = 0; x <= maxX + CW + COL_GAP; x += CW + COL_GAP) {
    for (let y = 0; y <= maxY + GAP; y += 20) if (free({ x, y })) return { x, y }
  }
  return { x: maxX + CW + COL_GAP, y: 0 }
}

/** 補齊沒有位置的卡片（其他卡片不動）。已不存在的卡片位置丟掉。 */
export function ensureLayout(layout: Layout, cards: Card[], hints: Record<string, Pos> = {}): Layout {
  const out: Layout = {}
  const live = new Set(cards.map(c => c.key))
  for (const k of Object.keys(layout)) if (live.has(k)) out[k] = layout[k]
  const occ: Rect[] = cards.filter(c => out[c.key]).map(c => ({ ...out[c.key], w: CW, h: cardHeight(c) }))
  for (const c of cards) {
    if (out[c.key]) continue
    const p = placeFree(occ, cardHeight(c), hints[c.key])
    out[c.key] = p
    occ.push({ ...p, w: CW, h: cardHeight(c) })
  }
  return out
}

/** 重新排整齊：只改位置，不改任何關係。一欄放不下就換下一欄。 */
export function tidy(cards: Card[], viewH = 600): Layout {
  const H = Math.max(600, viewH)
  const out: Layout = {}
  let x = 0; let y = 0
  for (const c of cards) {
    const h = cardHeight(c)
    if (y > 0 && y + h > H) { x += CW + COL_GAP; y = 0 }
    out[c.key] = { x, y }
    y += h + GAP
  }
  return out
}

/** 每個動作在畫布上的方塊（供畫線與命中）。 */
export interface NodeBox { x: number; y: number; w: number; h: number; loose: boolean }
export function nodeBoxes(m: PModel, cards: Card[], layout: Layout): Map<string, NodeBox> {
  const out = new Map<string, NodeBox>()
  for (const c of cards) {
    const p = layout[c.key] ?? { x: 0, y: 0 }
    if (c.gkey) {
      c.ids.forEach((id, k) => {
        const ind = m.atomicOf[id] ? 16 : 0
        out.set(id, { x: p.x + 8 + ind, y: p.y + HH + PAD + k * RH + 3, w: CW - 16 - ind, h: RH - 6, loose: false })
      })
    } else out.set(c.ids[0], { x: p.x, y: p.y, w: CW, h: RH, loose: true })
  }
  return out
}

// ── 復原 ──
export const UNDO_LIMIT = 100
export function pushUndo(stack: Snapshot[], snap: Snapshot): Snapshot[] {
  const next = [...stack, snap]
  return next.length > UNDO_LIMIT ? next.slice(next.length - UNDO_LIMIT) : next
}
export function popUndo(stack: Snapshot[]): { stack: Snapshot[]; snap: Snapshot | null } {
  if (!stack.length) return { stack, snap: null }
  return { stack: stack.slice(0, -1), snap: stack[stack.length - 1] }
}

// ── 後端 ⇄ 前端 ──
export interface ApiPrecedence {
  mode: 'level' | 'explicit'
  edges: Array<{ wi_row_id: string; pred_wi_row_id: string }>
  groups: Array<{ key: string; members: string[] }>
  atomics: Array<{ key: string; group: string | null; members: string[] }>
  layout?: { cards: Record<string, Pos> } | null
  revision_no: number
  derive_issue?: string | null
}

/**
 * 後端資料轉成模型。不在 validIds 的列丟掉。
 * atomic 的成員必須在同一個 group（舊的排沒有這個限制，與 scripts/convert_precedence_to_explicit.py 同一套處理）：
 * - 成員都沒有 group：自動建一個新 group（編號取未用最小值）把它們放進去，計入 autoGroups。
 * - 成員分散在不同 group、或只有部分在 group：這個 atomic 拆掉（成員留在原 group），計入 droppedAtomics，使用者要重建。
 */
export function fromApi(
  d: ApiPrecedence, validIds: Set<string>,
): { model: PModel; droppedAtomics: number; autoGroups: number } {
  const m = emptyModel()
  const seen = new Set<string>()
  for (const e of d.edges) {
    const k = `${e.pred_wi_row_id}>${e.wi_row_id}`
    if (seen.has(k) || !validIds.has(e.wi_row_id) || !validIds.has(e.pred_wi_row_id)) continue
    seen.add(k)
    m.edges.push({ pred: e.pred_wi_row_id, row: e.wi_row_id })
  }
  for (const g of d.groups) for (const id of g.members) if (validIds.has(id)) m.groupOf[id] = g.key
  for (const a of d.atomics) for (const id of a.members) if (validIds.has(id)) m.atomicOf[id] = a.key
  let autoGroups = 0
  for (const a of atomicKeys(m)) {
    const ids = Object.keys(m.atomicOf).filter(id => m.atomicOf[id] === a)
    if (ids.some(id => m.groupOf[id])) continue
    const key = nextKey('cub', Object.values(m.groupOf))
    if (!key) continue
    for (const id of ids) m.groupOf[id] = key
    autoGroups++
  }
  const bad = atomicViolations(m)
  for (const id of Object.keys(m.atomicOf)) if (bad.includes(m.atomicOf[id])) delete m.atomicOf[id]
  return { model: m, droppedAtomics: bad.length, autoGroups }
}

export interface PutBody {
  expected_revision_no: number
  edges: Array<{ wi_row_id: string; pred_wi_row_id: string }>
  groups: Array<{ key: string; members: string[] }>
  atomics: Array<{ key: string; group: string; members: string[] }>
}

/** 模型轉成 PUT 內容（整份取代）。成員依 order 排，輸出穩定。 */
export function toPutBody(m: PModel, order: string[], revision: number): PutBody {
  const inOrder = (ids: string[]): string[] => order.filter(id => ids.includes(id))
  return {
    expected_revision_no: revision,
    edges: m.edges.map(e => ({ wi_row_id: e.row, pred_wi_row_id: e.pred })),
    groups: groupKeys(m).map(key => ({ key, members: inOrder(Object.keys(m.groupOf).filter(id => m.groupOf[id] === key)) })),
    atomics: atomicKeys(m).map(key => {
      const members = inOrder(Object.keys(m.atomicOf).filter(id => m.atomicOf[id] === key))
      return { key, group: m.groupOf[members[0]], members }
    }),
  }
}

// ── 左欄分組：依原話 ──
export interface SrcRow { id: string; sourceText?: string | null; sourceGroupKey?: string | null; wiGroup?: string | null }
export interface SrcGroup { key: string; title: string | null; ids: string[] }

/** 連續、同一個原話（source_group_key）的列歸一組；沒有原話用作業名稱（wi_group），再沒有就各自成一組。 */
export function sourceGroups(rows: SrcRow[]): SrcGroup[] {
  const out: SrcGroup[] = []
  for (const r of rows) {
    const k = r.sourceGroupKey ? `src:${r.sourceGroupKey}` : r.wiGroup ? `wg:${r.wiGroup}` : `row:${r.id}`
    const last = out[out.length - 1]
    if (last && last.key === k) { last.ids.push(r.id); if (!last.title && r.sourceText) last.title = r.sourceText; continue }
    out.push({ key: k, title: r.sourceText || r.wiGroup || null, ids: [r.id] })
  }
  return out
}

/** Shift 連選：兩個動作之間（含）依顯示順序全勾。 */
export function rangeBetween(flat: string[], a: string, b: string): string[] {
  const i = flat.indexOf(a); const j = flat.indexOf(b)
  if (i < 0 || j < 0) return [b]
  return flat.slice(Math.min(i, j), Math.max(i, j) + 1)
}
