// 共用存檔 hook（ADR-035 D10 F1）：步驟 4 的「儲存」與步驟 5 的「儲存」走同一支。
import { useQueryClient, type QueryClient } from '@tanstack/react-query'
import { derive } from '../level-system/logic'
import { usePrecedenceStore } from '../level-system/precedenceStore'
import { useLevelStore } from '../level-system/store'
import { useSaveWorksheet, type SaveResult } from './api'
import { workRowsKey } from './drafts/api'
import { buildSaveBody } from './savePayload'
import { levelSnapshot, useWiStore } from './store'
import { useRowNarr } from './useRowNarr'

const REREAD_TIMEOUT_MS = 15_000

/** 標成要重讀並等它讀完；回傳有沒有讀到（失敗、離線、等太久都是沒有）。沒有人在看的資料不讀，也算沒有。 */
async function reread(qc: QueryClient, queryKey: string[]): Promise<boolean> {
  await qc.invalidateQueries({ queryKey, refetchType: 'none' })
  await Promise.race([qc.refetchQueries({ queryKey }), new Promise((r) => setTimeout(r, REREAD_TIMEOUT_MS))])
  return qc.getQueryState(queryKey)?.isInvalidated === false
}

/** 寫入成功後重讀工時表；讀不到就告訴使用者「已寫入，但畫面沒有更新」。 */
export async function rereadWorksheet(qc: QueryClient, ws: string): Promise<void> {
  if (!(await reread(qc, ['worksheet', ws])) && useWiStore.getState().loadedWsId === ws) useWiStore.setState({ notice: { ws, kind: 'stale' } })
}

/** 放棄畫面上的修改，改用伺服器的內容。先讀到才放棄；讀不到回 false，修改留著。 */
export async function reloadWorksheet(qc: QueryClient, ws: string): Promise<boolean> {
  const prec = ['precedence', ws]
  const ok = await Promise.all([reread(qc, ['worksheet', ws]), qc.getQueryState(prec) ? reread(qc, prec) : true])
  if (!ok.every(Boolean)) return false
  if (useWiStore.getState().loadedWsId !== ws) return true  // 已經離開
  void qc.invalidateQueries({ queryKey: workRowsKey(ws) })
  usePrecedenceStore.getState().reset()
  useWiStore.setState((s) => ({ loadedWsId: null, notice: null, reloadSeq: s.reloadSeq + 1 }))
  return true
}

export function useSaveWorkspace(worksheetId: string) {
  const save = useSaveWorksheet(worksheetId)
  const qc = useQueryClient()
  const rowNarr = useRowNarr()

  /** 存目前的表與 level，請在 `runWrite` 裡呼叫。`reread`：讀回工時表完成；等它完成才解鎖，畫面上才是伺服器存的內容。 */
  async function saveTable(): Promise<{ res: SaveResult; reread: Promise<void> }> {
    const { rows, revisionNo } = useWiStore.getState()
    const lv = useLevelStore.getState()
    const level = levelSnapshot()
    const res = await save.mutateAsync(buildSaveBody(rows, derive(rows, lv.levelMap, lv.groupMeta, rowNarr), revisionNo))
    const st = useWiStore.getState()
    // 途中換到別份，或離開又回來重讀過：畫面不是送出的那份，不能標成已存，也不能寫新版號（之後存檔會蓋掉剛存的）
    if (st.loadedWsId === worksheetId && st.rows === rows) {
      if (typeof res.revision_no === 'number') st.setRevisionMeta({ revisionNo: res.revision_no, contentHash: res.content_hash ?? null })
      st.markClean(level)
      useWiStore.setState({ notice: null })
    }
    void qc.invalidateQueries({ queryKey: ['wi-preview'] })
    void qc.invalidateQueries({ queryKey: ['versions'] })
    void qc.invalidateQueries({ queryKey: workRowsKey(worksheetId) })  // 步驟 4 的檢查跟著存檔後的內容
    return { res, reread: rereadWorksheet(qc, worksheetId) }
  }

  return { saveTable }
}
