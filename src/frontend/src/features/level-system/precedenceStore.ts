// ADR-046：工序關係畫面的前端狀態。編輯都在這裡（含復原），按「儲存」才送後端。
// 位置（layout）不算修改：拖完另外存（debounce），不 bump revision。
import { create } from 'zustand'
import {
  canon, cardsOf, emptyModel, ensureLayout, popUndo, pushUndo, resolveOverlaps, tidy,
  type Layout, type PModel, type Snapshot,
} from './precedenceLogic'

// 動作設定（levelMap）在 level store；這裡不能 import 它（循環），由 level store 載入時登記讀寫。
let attrsAccess: { get: () => unknown; set: (v: unknown) => void } | null = null
export function registerAttrsAccess(a: { get: () => unknown; set: (v: unknown) => void }): void { attrsAccess = a }
const attrsNow = (): unknown => (attrsAccess ? attrsAccess.get() : undefined)
const sameAttrs = (a: unknown, b: unknown): boolean => a === b || JSON.stringify(a) === JSON.stringify(b)

// 文字／數字輸入：一次聚焦期間（到失焦為止）只推一筆復原，不要每按一鍵一筆。
let attrsSession: string | null = null

interface PrecState {
  /** 載入的是哪一份工時表（null＝尚未載入） */
  loadedWs: string | null
  loadedRevision: number | null
  mode: 'level' | 'explicit'
  deriveIssue: string | null
  droppedAtomics: number
  /** 讀入時替「成員都沒有 group 的 atomic」自動建的 group 數 */
  autoGroups: number
  model: PModel
  baseline: string
  layout: Layout
  layoutDirty: boolean
  undo: Snapshot[]
  /** 後端回 PRECEDENCE_CYCLE 時環上的動作（畫面高亮） */
  cycle: string[]
  isDirty: () => boolean
  load: (p: {
    ws: string; revision: number; mode: 'level' | 'explicit'; deriveIssue: string | null
    model: PModel; droppedAtomics: number; autoGroups: number; layout: Layout | null; order: string[]
  }) => void
  /** 改模型（記一筆復原）。layoutHints：新卡片想放的位置（會避開別的卡片）。 */
  edit: (fn: (m: PModel) => PModel, order: string[], hints?: Record<string, { x: number; y: number }>, alsoAttrs?: () => void) => void
  /**
   * 只改動作設定（離線、固定站、通用…）：與線、group 同一個復原堆疊。結果沒變就不推。
   * session：給文字／數字輸入用，同一個 session 在失焦（endAttrsSession）前最多推一筆。
   */
  editAttrs: (fn: () => void, session?: string) => void
  endAttrsSession: () => void
  /** 清空復原（存檔成功、重新載入後：舊快照會把新狀態蓋回去） */
  clearUndo: () => void
  moveCard: (key: string, x: number, y: number, snapshot: boolean) => void
  /** 放開卡片：壓到別人就把別人推開（放開的這張不動）。 */
  settleCard: (key: string, order: string[]) => void
  doTidy: (order: string[], viewH: number) => void
  undoOnce: (order: string[]) => boolean
  setCycle: (ids: string[]) => void
  /** 儲存成功：目前模型成為新基準 */
  /** `sent`：送出的內容；存檔期間又改的仍算未存 */
  markSaved: (revision: number, sent: PModel) => void
  /** 位置存好了。只有「送出去的那份位置」還是現在的位置才清掉未存標記（送出期間又拖動過就維持未存）。 */
  markLayoutSaved: (sent: Layout) => void
  reset: () => void
}

const init = {
  loadedWs: null, loadedRevision: null, mode: 'explicit' as const, deriveIssue: null, droppedAtomics: 0, autoGroups: 0,
  model: emptyModel(), baseline: canon(emptyModel()), layout: {} as Layout, layoutDirty: false,
  undo: [] as Snapshot[], cycle: [] as string[],
}

export const usePrecedenceStore = create<PrecState>((set, get) => ({
  ...init,
  isDirty: () => get().loadedWs !== null && canon(get().model) !== get().baseline,

  load: ({ ws, revision, mode, deriveIssue, model, droppedAtomics, autoGroups, layout, order }) => {
    const cards = cardsOf(model, order)
    // 沒有存過位置：整張排整齊；有存過：只補新卡片
    const had = !!(layout && Object.keys(layout).length)
    const lay0 = had ? ensureLayout(layout!, cards) : tidy(cards)
    // 載入時把重疊的卡片推開（舊資料、拖動後重新整理留下的）
    const fixed = resolveOverlaps(cards, lay0)
    set({
      loadedWs: ws, loadedRevision: revision, mode, deriveIssue, model, droppedAtomics, autoGroups,
      baseline: canon(model), layout: fixed.layout, layoutDirty: !had || fixed.changed,
      undo: [], cycle: [],
    })
    attrsSession = null
  },

  edit: (fn, order, hints = {}, alsoAttrs) => {
    const s = get()
    const next = fn(s.model)
    if (next === s.model && !alsoAttrs) return
    const cards = cardsOf(next, order)
    // group 成員變多／變少時卡片高度會變，重算碰撞；沒重疊的卡片不動
    const lay = resolveOverlaps(cards, ensureLayout(s.layout, cards, hints)).layout
    set({
      undo: pushUndo(s.undo, { model: s.model, layout: s.layout, attrs: attrsNow() }),
      model: next, layout: lay, layoutDirty: true, cycle: [],
    })
    attrsSession = null
    alsoAttrs?.()
  },

  editAttrs: (fn, session) => {
    const s = get()
    const before = attrsNow()
    fn()
    if (sameAttrs(before, attrsNow())) return
    if (session !== undefined && attrsSession === session) return  // 同一個聚焦期間已經推過一筆
    attrsSession = session ?? null
    set({ undo: pushUndo(s.undo, { model: s.model, layout: s.layout, attrs: before }) })
  },

  endAttrsSession: () => { attrsSession = null },

  clearUndo: () => { attrsSession = null; set({ undo: [] }) },

  settleCard: (key, order) => {
    const s = get()
    const r = resolveOverlaps(cardsOf(s.model, order), s.layout, new Set([key]))
    if (r.changed) set({ layout: r.layout, layoutDirty: true })
  },

  moveCard: (key, x, y, snapshot) => {
    const s = get()
    set({
      undo: snapshot ? pushUndo(s.undo, { model: s.model, layout: s.layout, attrs: attrsNow() }) : s.undo,
      layout: { ...s.layout, [key]: { x, y } }, layoutDirty: true,
    })
  },

  doTidy: (order, viewH) => {
    const s = get()
    set({
      undo: pushUndo(s.undo, { model: s.model, layout: s.layout, attrs: attrsNow() }),
      layout: tidy(cardsOf(s.model, order), viewH), layoutDirty: true,
    })
  },

  undoOnce: (order) => {
    const s = get()
    const { stack, snap } = popUndo(s.undo)
    if (!snap) return false
    attrsSession = null
    if (snap.attrs !== undefined && attrsAccess) attrsAccess.set(snap.attrs)
    set({
      undo: stack, model: snap.model, layout: ensureLayout(snap.layout, cardsOf(snap.model, order)),
      layoutDirty: true, cycle: [],
    })
    return true
  },

  setCycle: (ids) => set({ cycle: ids }),
  markSaved: (revision, sent) => set({ baseline: canon(sent), loadedRevision: revision, mode: 'explicit', deriveIssue: null, cycle: [], undo: [] }),
  markLayoutSaved: (sent) => set(s => (s.layout === sent ? { layoutDirty: false } : {})),
  reset: () => set({ ...init, model: emptyModel(), layout: {}, undo: [], cycle: [] }),
}))
