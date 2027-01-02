import { create } from 'zustand'
import type { Distances } from './cycle'
import { subtotalTmu, sumTmu } from './frequency'
import { useLevelStore } from '../level-system/store'
import { usePrecedenceStore } from '../level-system/precedenceStore'

/** Level／LB 標記的快照（levelMap、groupMeta、workerCubMeta）；用來判斷 level 有沒有未存檔的修改。 */
export function levelSnapshot(): string {
  const s = useLevelStore.getState()
  return JSON.stringify([s.levelMap, s.groupMeta, s.workerCubMeta])
}

export interface Row {
  id: string
  seq: 'GM' | 'CM'
  handCode: string
  freq: number
  simoGroup: string
  /** 情境欄。`component`／`where` 只有本地新加的列帶得到（後端 WiRow 沒有這兩欄）。 */
  nv: { obj: string; from: string; to: string; component?: string; where?: string }
  /** 工具 vocab id（LB 投影工具生命週期用；`wi_rows.tool_vocab_id`）。存檔須帶回，否則工具會被丟掉。 */
  toolVocab: string | null
  /** 站別／零件（顯示與 LB 投影 passthrough；`wi_rows.sub_activity`／`key_parts`）。存檔須帶回。 */
  subActivity: string | null
  keyParts: string | null
  /**
   * 後端中文敘述（`most_cycles.narrative_zh`）。**本地新加的列一律留空**——把 `i18n.t`
   * 的產物凍進 state 會讓那些列永遠停在加入當下的語言。顯示請走 `useRowNarr()`。
   */
  narr: string
  /** 作業名稱（ADR-035 D10；`wi_rows.wi_group`）。本地新加的列由編輯器帶入。 */
  wiGroup: string | null
  /**
   * 後端英文敘述（`most_cycles.narrative_en`）。`null` 代表 API 尚未提供英文欄位值；
   * 空字串則保留後端的明確空值語意，不在前端翻譯或猜測。
   */
  narrEn: string | null
  tmu: number
  seconds: number
  payload: unknown   // CycleIn
  /** ADR-038 D6：每列距離狀態。存檔只帶 distanceStatusChanged 的列；其餘不帶，後端保留既有值並套用「改了距離輸入就退回」（W7b） */
  distanceStatus?: 'confirmed' | 'manual' | 'not_applicable' | null
  /** 使用者在畫面上改了距離狀態（W8）；只有這些列存檔時才帶 distance_status，其餘讓後端保留 */
  distanceStatusChanged?: boolean
  /** 標「無距離」（或之後改「手動」）時清掉、現在仍是 0 的距離：說明「原本多少」，改回未標示時放回去。存檔時一起送 */
  clearedDistance?: Distances
  /** 原話（唯讀；`wi_rows.source_text`）。存檔不帶：後端以既有值為準 */
  sourceText?: string | null
  /** 同一句原話拆出來的列共用的鍵（唯讀；`wi_rows.source_group_key`）。工序關係畫面用它分組 */
  sourceGroupKey?: string | null
  sourceRowNo?: number | null
}

/** conflict：存檔時別處已更新（409）；stale：已寫入但沒讀回；unknown：等太久，不知道有沒有寫入 */
export type SyncNoticeKind = 'conflict' | 'stale' | 'unknown'
/** 寫入加讀回最多鎖這麼久；後端存大表要幾秒，留足餘裕 */
export const WRITE_TIMEOUT_MS = 60_000

interface WiState {
  rows: Row[]
  /** 表上有沒有尚未存檔的修改（讀回工時表時清除；任何本地修改設為 true）。寫入編輯區前要先存檔。 */
  dirty: boolean
  /** 上次讀回或存檔時的 level 快照（level／LB 標記只存在 level store，不經 rows） */
  levelBaseline: string | null
  /** 正在寫入並重讀的工時表（id → 這一次的代號）：那一份的頁面鎖住不給改，免得這段期間的修改被讀回的內容蓋掉。別份不受影響 */
  writing: Record<string, symbol>
  /** 寫入期間鎖住那一份；已經在寫入就不做（連按兩次只送一次）。超過 `WRITE_TIMEOUT_MS` 沒完成就解鎖，請人重新載入確認 */
  runWrite: (worksheetId: string, fn: () => Promise<void>) => Promise<void>
  /** 畫面和伺服器對不上、要人處理的事（`SyncNotice` 顯示，附「重新載入」） */
  notice: { ws: string; kind: SyncNoticeKind } | null
  /** 加一＝用讀回的內容重新載入，即使表上有未存檔修改（使用者確認放棄） */
  reloadSeq: number
  /** R1：server revision；save 時作 base_revision */
  revisionNo: number | null
  contentHash: string | null
  /** 目前表上載入的是哪一份工時表（同一份、同一 revision 又有未存檔修改時，重新掛載的元件不得用伺服器資料蓋掉） */
  loadedWsId: string | null
  addRow: (r: Row) => void
  delRow: (id: string) => void
  setRows: (rows: Row[]) => void
  /** 從後端讀回整份工時表（不算本地修改） */
  loadRows: (rows: Row[]) => void
  /** 表與 level 都視為已存（記下 level 快照）。存檔成功後帶送出當下的快照 `level`：之後又動的 level 仍算未存檔 */
  markClean: (level?: string) => void
  /** 表或 level 有沒有尚未存檔的修改 */
  hasUnsaved: () => boolean
  /** BL-ENG-28：只有 level（步驟 3 開頁的自動整理或 level 修改）沒存，表上沒有其他修改 */
  levelOnlyUnsaved: () => boolean
  updateRows: (patch: (r: Row) => Row) => void
  setRevisionMeta: (meta: { revisionNo: number | null; contentHash?: string | null }) => void
  totalTmu: () => number | null   // 有列算不出小計就是 null；ADR-020：SIMO 標記列（simoGroup 非空）貢獻 0，其餘 Σ(tmu × freq)
}

export const useWiStore = create<WiState>((set, get) => ({
  rows: [],
  dirty: false,
  levelBaseline: null,
  revisionNo: null,
  contentHash: null,
  loadedWsId: null,
  writing: {},
  notice: null,
  reloadSeq: 0,
  runWrite: async (ws, fn) => {
    if (get().writing[ws]) return
    const mine = Symbol(ws)
    set((s) => ({ writing: { ...s.writing, [ws]: mine } }))
    const unlock = () => set((s) => {
      if (s.writing[ws] !== mine) return {}  // 逾時後又開始了下一次：那一次的鎖不歸這裡管
      const { [ws]: _done, ...rest } = s.writing
      return { writing: rest }
    })
    const timer = setTimeout(() => { unlock(); set({ notice: { ws, kind: 'unknown' } }) }, WRITE_TIMEOUT_MS)
    try { await fn() } finally { clearTimeout(timer); unlock() }
  },
  addRow: (r) => set((s) => ({ rows: [...s.rows, r], dirty: true })),
  delRow: (id) => set((s) => ({ rows: s.rows.filter((x) => x.id !== id), dirty: true })),
  setRows: (rows) => set({ rows, dirty: true }),
  loadRows: (rows) => set({ rows, dirty: false }),
  markClean: (level) => set((s) => ({
    dirty: false, levelBaseline: level ?? levelSnapshot(),
    rows: s.rows.some((r) => r.distanceStatusChanged) ? s.rows.map((r) => (r.distanceStatusChanged ? { ...r, distanceStatusChanged: false } : r)) : s.rows,
  })),
  levelOnlyUnsaved: () => {
    const s = get()
    return !s.dirty && ((s.levelBaseline !== null && s.levelBaseline !== levelSnapshot()) || usePrecedenceStore.getState().isDirty())
  },
  // ADR-046：工序關係（線／group／atomic）的未存修改也算
  hasUnsaved: () => {
    const s = get()
    return s.dirty || (s.levelBaseline !== null && s.levelBaseline !== levelSnapshot()) || usePrecedenceStore.getState().isDirty()
  },
  updateRows: (patch) => set((s) => ({ rows: s.rows.map(patch), dirty: true })),
  setRevisionMeta: ({ revisionNo, contentHash }) =>
    set({
      revisionNo,
      contentHash: contentHash === undefined ? get().contentHash : contentHash,
    }),
  totalTmu: () => {
    return sumTmu(get().rows.map((r) => subtotalTmu(r.tmu, r.freq, r.simoGroup)))  // ADR-020：SIMO 標記列為 0（時間由主列吸收）
  },
}))
