// ADR-046：工序關係畫面的前端狀態。編輯都在這裡（含復原），按「儲存」才送後端。
// 位置（layout）不算修改：拖完另外存（debounce），不 bump revision。
import { create } from 'zustand'
import {
  canon, cardsOf, emptyModel, ensureLayout, popUndo, pushUndo, tidy,
  type Layout, type PModel, type Snapshot,
} from './precedenceLogic'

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
  edit: (fn: (m: PModel) => PModel, order: string[], hints?: Record<string, { x: number; y: number }>) => void
  moveCard: (key: string, x: number, y: number, snapshot: boolean) => void
  doTidy: (order: string[], viewH: number) => void
  undoOnce: (order: string[]) => boolean
  setCycle: (ids: string[]) => void
  /** 儲存成功：目前模型成為新基準 */
  markSaved: (revision: number) => void
  markLayoutSaved: () => void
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
    const lay = layout && Object.keys(layout).length ? ensureLayout(layout, cards) : tidy(cards)
    set({
      loadedWs: ws, loadedRevision: revision, mode, deriveIssue, model, droppedAtomics, autoGroups,
      baseline: canon(model), layout: lay, layoutDirty: !(layout && Object.keys(layout).length),
      undo: [], cycle: [],
    })
  },

  edit: (fn, order, hints = {}) => {
    const s = get()
    const next = fn(s.model)
    if (next === s.model) return
    const lay = ensureLayout(s.layout, cardsOf(next, order), hints)
    set({
      undo: pushUndo(s.undo, { model: s.model, layout: s.layout }),
      model: next, layout: lay, layoutDirty: true, cycle: [],
    })
  },

  moveCard: (key, x, y, snapshot) => {
    const s = get()
    set({
      undo: snapshot ? pushUndo(s.undo, { model: s.model, layout: s.layout }) : s.undo,
      layout: { ...s.layout, [key]: { x, y } }, layoutDirty: true,
    })
  },

  doTidy: (order, viewH) => {
    const s = get()
    set({
      undo: pushUndo(s.undo, { model: s.model, layout: s.layout }),
      layout: tidy(cardsOf(s.model, order), viewH), layoutDirty: true,
    })
  },

  undoOnce: (order) => {
    const s = get()
    const { stack, snap } = popUndo(s.undo)
    if (!snap) return false
    set({
      undo: stack, model: snap.model, layout: ensureLayout(snap.layout, cardsOf(snap.model, order)),
      layoutDirty: true, cycle: [],
    })
    return true
  },

  setCycle: (ids) => set({ cycle: ids }),
  markSaved: (revision) => set(s => ({ baseline: canon(s.model), loadedRevision: revision, mode: 'explicit', deriveIssue: null, cycle: [] })),
  markLayoutSaved: () => set({ layoutDirty: false }),
  reset: () => set({ ...init, model: emptyModel(), layout: {}, undo: [], cycle: [] }),
}))
