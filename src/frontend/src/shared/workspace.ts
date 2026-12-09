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
  /** 工時表頁目前的步驟（ADR-039 D5）：1 輸入與審核、2 動作與距離、3 工序關係、4 核准與匯出 */
  worksheetStep: WorksheetStep
  setWorksheetStep: (s: WorksheetStep) => void
  /** 核准被擋時要在步驟 2 標出的列（wi_row_id；ADR-039 U4） */
  focusRowIds: string[]
  setFocusRowIds: (ids: string[]) => void
}

export type WorksheetStep = 1 | 2 | 3 | 4

export const useWorkspace = create<WorkspaceState>((set) => ({
  activeWs: ACTIVE_WS,
  activeCaseMeta: null,
  setActiveWs: (id) => set({ activeWs: id }),
  // 打開另一份工時表時從步驟 1 開始
  setActiveCase: (id, meta) => set((s) => (s.activeWs === id ? { activeWs: id, activeCaseMeta: meta }
    : { activeWs: id, activeCaseMeta: meta, worksheetStep: 1, focusRowIds: [] })),
  worksheetStep: 1,
  setWorksheetStep: (worksheetStep) => set({ worksheetStep }),
  focusRowIds: [],
  setFocusRowIds: (focusRowIds) => set({ focusRowIds }),
}))
