import { create } from 'zustand'
import { ACTIVE_WS } from './config'

// 案件情境（ADR-021 Phase 3）：進入「編輯工時表」時由分析案件頁寫入，
// 工時表頁（WorksheetPage）的狀態列直接讀取渲染。
export interface ActiveCaseMeta {
  processName: string
  productName: string
  skuName: string
  versionNo: string
  status: string
}

// 作用中的 worksheet（由分析案件「編輯工時表／新建案件」進入時設定；
// MOST 工作台 Tab3、Level System、匯入精靈共用）
interface WorkspaceState {
  activeWs: string
  activeCaseMeta: ActiveCaseMeta | null
  setActiveWs: (id: string) => void
  /** 進入案件編輯情境：一併寫入 worksheet id 與案件 meta（ADR-021 Phase 3） */
  setActiveCase: (id: string, meta: ActiveCaseMeta) => void
  /** 工時表頁目前的步驟（ADR-041 §1）：1 工作站、2 輸入、3 物件歸區、4 草稿與工時表、5 工序關係、6 審核發布 */
  worksheetStep: WorksheetStep
  setWorksheetStep: (s: WorksheetStep) => void
  /** 核准被擋時要在步驟 4 標出的列（wi_row_id；ADR-039 U4） */
  focusRowIds: string[]
  setFocusRowIds: (ids: string[]) => void
  /** 送出後使用者已離開那一列才失敗的操作：放這裡，離開工時表頁再回來仍看得到；由使用者關掉 */
  rowFailures: RowFailure[]
  addRowFailure: (f: RowFailure) => void
  /** 不給 `id`＝這份工時表的全部清掉（按「關閉」）；給 `id`＝那一列後來存成功了 */
  clearRowFailures: (ws: string, id?: string) => void
}

export interface RowFailure { ws: string; id: string; position: string; reason: string }
/** 只顯示這一份工時表的：別份的「第 N 列」會看錯。 */
export const failuresOf = (all: readonly RowFailure[], ws: string): RowFailure[] => all.filter(f => f.ws === ws)

// worksheet id 一律是 UUID；網址與 store 入口都用同一條規則驗證（縱深防禦，避免任意字串進 API 路徑）
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
export const isWorksheetId = (id: string): boolean => UUID_RE.test(id)

export type WorksheetStep = 1 | 2 | 3 | 4 | 5 | 6

export const useWorkspace = create<WorkspaceState>((set) => ({
  activeWs: ACTIVE_WS,
  activeCaseMeta: null,
  // 空字串＝清除；非 UUID 忽略
  setActiveWs: (id) => { if (id === '' || isWorksheetId(id)) set({ activeWs: id }) },
  // 打開另一份工時表時從步驟 1 開始
  setActiveCase: (id, meta) => set((s) => (s.activeWs === id ? { activeWs: id, activeCaseMeta: meta }
    : { activeWs: id, activeCaseMeta: meta, worksheetStep: 1, focusRowIds: [] })),
  worksheetStep: 1,
  setWorksheetStep: (worksheetStep) => set({ worksheetStep }),
  focusRowIds: [],
  setFocusRowIds: (focusRowIds) => set({ focusRowIds }),
  rowFailures: [],
  addRowFailure: (f) => set(s => ({ rowFailures: [...s.rowFailures, f] })),
  clearRowFailures: (ws, id) => set(s => ({ rowFailures: s.rowFailures.filter(f => f.ws !== ws || (id !== undefined && f.id !== id)) })),
}))
