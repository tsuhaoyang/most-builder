// 步驟 4 統一列表與一次確認（ADR-041 §2.6、§3.4；後端 F2）。型別取自 OpenAPI 產生的 api.d.ts。
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiGet, apiPost } from '../../../shared/api/client'
import type { components } from '../../../shared/types/api'
import { contentOf } from './logic'
import { draftObjectsKey, draftsKey, updateCachedDrafts, workRowsKey, type WiDraftCommitOut } from './api'

export { workRowsKey }

export type WorkRows = components['schemas']['WorkRowsOut']
export type WorkRow = components['schemas']['WorkRowOut']
export type RowIssue = components['schemas']['RowIssueOut']

export const useWorkRows = (wsId: string, enabled = true) =>
  useQuery({
    queryKey: workRowsKey(wsId),
    queryFn: () => apiGet<WorkRows>(`/api/v2/worksheets/${wsId}/work-rows`),
    enabled: !!wsId && enabled,
    refetchOnWindowFocus: false,
  })

/** 「已核對」：看過 AI 解析出的不認得代碼、確認沒問題（不必改內容）。只有帶這個提示的草稿可核對。 */
export const useReviewRow = (wsId: string) => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (rowId: string) =>
      apiPost<components['schemas']['RowReviewOut']>(`/api/v2/worksheets/${wsId}/rows/${rowId}/review`, {}),
    onSettled: (_data, _err, rowId) => {
      qc.invalidateQueries({ queryKey: workRowsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      qc.invalidateQueries({ queryKey: ['row-events', wsId, rowId] })
    },
  })
}

/** 可以「略過」的提示代碼（後端 DismissableHint）。 */
export type DismissableHint = components['schemas']['RowDismissIn']['code']

/** 「略過」提示（ADR-049 A4）：不改內容，後端記下之後該列不再顯示這個提示。 */
export const useDismissHint = (wsId: string) => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ rowId, code }: { rowId: string; code: DismissableHint }) =>
      apiPost<components['schemas']['RowReviewOut']>(`/api/v2/worksheets/${wsId}/rows/${rowId}/dismiss-hint`, { code }),
    onSettled: (_data, _err, v) => {
      qc.invalidateQueries({ queryKey: workRowsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      qc.invalidateQueries({ queryKey: ['row-events', wsId, v.rowId] })
    },
  })
}

export type ObjectCountPlan = components['schemas']['ObjectCountPlanOut']

/** 採用「這一句做 N 次」：後端把同一句同一物件的列一起改（全成或全不成），回傳改了哪些、哪些沒改與原因。 */
export const useAdoptObjectCount = (wsId: string) => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ rowId, plan }: { rowId: string; plan: ObjectCountPlan }) =>
      apiPost<ObjectCountPlan>(`/api/v2/worksheets/${wsId}/rows/${rowId}/adopt-object-count`,
        { expected_row_ids: plan.changed }),
    onSuccess: out => {  // 重讀回來之前打開抽屜，次數也要是新的
      const ids = new Set(out.changed)
      updateCachedDrafts(qc, wsId, d => (ids.has(d.id) ? { ...d, content: { ...contentOf(d), frequency: out.n } } : d))
    },
    onSettled: (_data, _err, v) => {
      qc.invalidateQueries({ queryKey: workRowsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      for (const id of v.plan.changed) qc.invalidateQueries({ queryKey: ['row-events', wsId, id] })
    },
  })
}

/** 確認全部未確認的列並寫入工時表（只確認一次）。有擋下的列 → 409 ROWS_BLOCKED（detail.rows）。 */
export const useConfirmAll = (wsId: string) => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (baseRevision: number) =>
      apiPost<WiDraftCommitOut>(`/api/v2/worksheets/${wsId}/work-rows/confirm`, { base_revision: baseRevision }),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      qc.invalidateQueries({ queryKey: workRowsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftObjectsKey(wsId) })
    },
  })
}
