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
