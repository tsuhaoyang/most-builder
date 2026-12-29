// 步驟 4 統一列表與一次確認（ADR-041 §2.6、§3.4；後端 F2）。型別取自 OpenAPI 產生的 api.d.ts。
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiGet, apiPost } from '../../../shared/api/client'
import type { components } from '../../../shared/types/api'
import { draftObjectsKey, draftsKey, workRowsKey, type WiDraftCommitOut } from './api'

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

/** 「略過」數量提示（ADR-049 A4）：不改內容，後端記下之後該列不再顯示這個提示。 */
export const useDismissHint = (wsId: string) => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ rowId, code }: { rowId: string; code: 'repeat_suggestion' | 'object_count' }) =>
      apiPost<components['schemas']['RowReviewOut']>(`/api/v2/worksheets/${wsId}/rows/${rowId}/dismiss-hint`, { code }),
    onSettled: (_data, _err, v) => {
      qc.invalidateQueries({ queryKey: workRowsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      qc.invalidateQueries({ queryKey: ['row-events', wsId, v.rowId] })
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
