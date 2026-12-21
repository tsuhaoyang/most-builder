// 工作區編輯區 API（ADR-038 D2／D3；後端 W1／W3）。型別一律取自 OpenAPI 產生的 api.d.ts。
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiDelete, apiGet, apiPatch, apiPost } from '../../../shared/api/client'
import type { components } from '../../../shared/types/api'

export type WiDraft = components['schemas']['WiDraftOut']
export type WiDraftContent = components['schemas']['WiDraftContent']
export type WiDraftList = components['schemas']['WiDraftListOut']
export type WiDraftCommitOut = components['schemas']['WiDraftCommitOut']
export type FromSentenceOut = components['schemas']['WiDraftFromSentenceOut']
export type WiAiStatus = components['schemas']['WiAiStatusOut']

export const draftsKey = (wsId: string) => ['worksheet-drafts', wsId] as const
/** 步驟 4 統一列表（`drafts/workRowsApi.ts`） */
export const workRowsKey = (wsId: string) => ['work-rows', wsId] as const

export const useDrafts = (wsId: string, enabled = true) =>
  useQuery({
    queryKey: draftsKey(wsId),
    queryFn: () => apiGet<WiDraftList>(`/api/v2/worksheets/${wsId}/drafts`),
    enabled: !!wsId && enabled,
    refetchOnWindowFocus: false,
  })

/** 寫入類動作成功後一律重新讀編輯區（後端是權威）。 */
function useDraftMutation<TIn, TOut>(wsId: string, fn: (input: TIn) => Promise<TOut>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    // 編輯區變了：統一列表（步驟 4）與物件清單（步驟 3）也跟著重讀
    onSettled: () => {
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      qc.invalidateQueries({ queryKey: workRowsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftObjectsKey(wsId) })
    },
  })
}

export const useCreateDrafts = (wsId: string) =>
  useDraftMutation(wsId, (items: Array<{ content: WiDraftContent; group_key?: string; order_in_group?: number }>) =>
    apiPost<WiDraftList>(`/api/v2/worksheets/${wsId}/drafts`, { items }))

export const usePatchDraft = (wsId: string) =>
  useDraftMutation(wsId, ({ id, content }: { id: string; content: WiDraftContent }) =>
    apiPatch<WiDraft>(`/api/v2/worksheet-drafts/${id}`, { content }))

export const useDeleteDraft = (wsId: string) =>
  useDraftMutation(wsId, (id: string) => apiDelete(`/api/v2/worksheet-drafts/${id}`))

// 確認與寫入只有一個入口：「確認全部未確認的列」（ADR-041 §1；`workRowsApi.useConfirmAll`）。

export const useBlankFromImport = (wsId: string) =>
  useDraftMutation(wsId, (importRowIds: string[]) =>
    apiPost<WiDraftList>(`/api/v2/worksheets/${wsId}/drafts/blank-from-import`, { import_row_ids: importRowIds }))

export const useFromSentence = (wsId: string) =>
  useDraftMutation(wsId, (body: { text: string; hand?: string | null; wi_group?: string | null }) =>
    apiPost<FromSentenceOut>(`/api/v2/worksheets/${wsId}/drafts/from-sentence`, body))

export const useWiAiStatus = () =>
  useQuery({
    queryKey: ['wi-ai-status'],
    queryFn: () => apiGet<WiAiStatus>('/api/v2/wi-ai/status'),
    staleTime: 60_000,
  })

// ── ADR-040 V3：步驟 1 的物件歸區與計算子步驟 ───────────────────────────────
export type DraftObjects = components['schemas']['DraftObjectsOut']
export type DraftObject = components['schemas']['DraftObjectOut']
export type DraftComputeOut = components['schemas']['DraftComputeOut']

export const draftObjectsKey = (wsId: string) => ['worksheet-draft-objects', wsId] as const

export const useDraftObjects = (wsId: string, enabled = true) =>
  useQuery({
    queryKey: draftObjectsKey(wsId),
    queryFn: () => apiGet<DraftObjects>(`/api/v2/worksheets/${wsId}/drafts/objects`),
    enabled: !!wsId && enabled,
    refetchOnWindowFocus: false,
  })

/** 只由 MOST 算（不呼叫 AI）：A 用區域座標、B 用高度門檻；只動待確認的草稿。 */
export const useComputeDraftDistances = (wsId: string) =>
  useDraftMutation(wsId, (draftIds?: string[]) =>
    apiPost<DraftComputeOut>(`/api/v2/worksheets/${wsId}/drafts/compute-distances`, draftIds ? { draft_ids: draftIds } : {}))

/** 相似提示「是」：候選併入上一版用過的正式詞彙（ADR-043 D5；後端檢查類別相容）。 */
export function useMergeCandidate(wsId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (b: { id: string; into: string }) => apiPost<unknown>(`/api/v2/vocab/${b.id}/merge`, { into_vocab_id: b.into }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: draftObjectsKey(wsId) })
      qc.invalidateQueries({ queryKey: draftsKey(wsId) })
      qc.invalidateQueries({ queryKey: ['vocab'] })
      qc.invalidateQueries({ queryKey: ['candidate-vocab', wsId] })
    },
  })
}

/** 相似提示「不是」：這個 SKU 不再提示這一對（ADR-043 D5）。 */
export function useNotSame(wsId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (b: { vocab_item_id: string; other_vocab_item_id: string }) =>
      apiPost<typeof b>(`/api/v2/worksheets/${wsId}/drafts/objects/not-same`, b),
    onSuccess: () => { qc.invalidateQueries({ queryKey: draftObjectsKey(wsId) }) },
  })
}
