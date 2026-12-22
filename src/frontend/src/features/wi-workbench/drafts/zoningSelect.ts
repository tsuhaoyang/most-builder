// 步驟 3「物件放哪個區域」的篩選與批量選取：純函式（不碰 DOM、不碰 React），可獨立測試。
import { zoneAllowed, VOCAB_KINDS, type VocabKind } from '../../../shared/vocab/kinds'

export interface Rect { left: number; top: number; right: number; bottom: number }

export interface ZoningFilter {
  /** 要顯示的類別；空集合＝什麼都不顯示 */
  kinds: ReadonlySet<string>
  /** 只看要處理的（還沒指定區域，或指定錯了） */
  onlyTodo: boolean
  /** 名稱（中英）包含的字，不分大小寫 */
  query: string
}

export interface ZoningObj { vocab_item_id: string; kind: string; name_zh: string; name_en?: string | null }

/** 拖出的框要多遠才算拖拉（否則當成點擊）。 */
export const DRAG_THRESHOLD_PX = 4

export function matchesQuery(o: Pick<ZoningObj, 'name_zh' | 'name_en'>, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return o.name_zh.toLowerCase().includes(q) || (o.name_en ?? '').toLowerCase().includes(q)
}

/** 類別篩選用的桶：已知類別用自己，其餘一律歸「其他」。 */
export const OTHER_KIND = 'other'
export type KindBucket = VocabKind | typeof OTHER_KIND
export const KIND_BUCKETS: readonly KindBucket[] = [...VOCAB_KINDS, OTHER_KIND]
export function kindBucket(kind: string): KindBucket {
  return (VOCAB_KINDS as readonly string[]).includes(kind) ? (kind as VocabKind) : OTHER_KIND
}

/** 套用篩選；回傳順序與輸入相同。 */
export function applyZoningFilter<T extends ZoningObj>(objs: readonly T[], f: ZoningFilter, isTodo: (o: T) => boolean): T[] {
  return objs.filter(o => f.kinds.has(kindBucket(o.kind)) && (!f.onlyTodo || isTodo(o)) && matchesQuery(o, f.query))
}

/** 每個類別有幾個（不看類別篩選本身，但看「只看要處理」與搜尋，讓類別鈕上的數字等於按下去會看到的數量）。不在已知類別的算「其他」。 */
export function countByKind<T extends ZoningObj>(objs: readonly T[], f: Pick<ZoningFilter, 'onlyTodo' | 'query'>, isTodo: (o: T) => boolean): Record<KindBucket, number> {
  const out = Object.fromEntries(KIND_BUCKETS.map(k => [k, 0])) as Record<KindBucket, number>
  for (const o of objs) {
    if ((f.onlyTodo && !isTodo(o)) || !matchesQuery(o, f.query)) continue
    out[kindBucket(o.kind)] += 1
  }
  return out
}

/** 「全選」要選的：看得到的列裡，扣掉手（手不能指定區域）。 */
export function selectAllIds<T extends Pick<ZoningObj, 'vocab_item_id' | 'kind'>>(visible: readonly T[]): string[] {
  return visible.filter(o => o.kind !== 'hand').map(o => o.vocab_item_id)
}

/** Shift 連選：anchor 與 target 之間（含兩端）在 ordered（目前看得到的順序）裡的 id。任一端不在清單裡就只回 target。 */
export function rangeBetween(ordered: readonly string[], anchor: string | null, target: string): string[] {
  const j = ordered.indexOf(target)
  const i = anchor === null ? -1 : ordered.indexOf(anchor)
  if (j < 0) return []
  if (i < 0) return [target]
  const [a, b] = i <= j ? [i, j] : [j, i]
  return ordered.slice(a, b + 1)
}

/** 兩個點組成的矩形（不論往哪個方向拖）。 */
export function rectFromPoints(x1: number, y1: number, x2: number, y2: number): Rect {
  return { left: Math.min(x1, x2), top: Math.min(y1, y2), right: Math.max(x1, x2), bottom: Math.max(y1, y2) }
}

/** 兩個矩形有沒有碰到（邊貼邊算碰到；面積為 0 的不算）。 */
export function rectsIntersect(a: Rect, b: Rect): boolean {
  if (b.right <= b.left || b.bottom <= b.top) return false
  return a.left <= b.right && a.right >= b.left && a.top <= b.bottom && a.bottom >= b.top
}

/** 拖拉有沒有超過門檻。 */
export function passedDragThreshold(dx: number, dy: number, threshold = DRAG_THRESHOLD_PX): boolean {
  return Math.hypot(dx, dy) > threshold
}

/** 框選結果套到目前勾選：add＝加入，remove＝取消（Ctrl/⌘）。回傳新集合，不改原集合。 */
export function applyMarquee(picked: ReadonlySet<string>, hit: readonly string[], mode: 'add' | 'remove'): Set<string> {
  const n = new Set(picked)
  for (const id of hit) { if (mode === 'add') n.add(id); else n.delete(id) }
  return n
}

/** 這個區域類型放不下的物件（批量放區前先檢查）。 */
export function blockedForZone<T extends Pick<ZoningObj, 'kind'>>(objs: readonly T[], zoneType: string): T[] {
  return objs.filter(o => !zoneAllowed(o.kind, zoneType))
}
