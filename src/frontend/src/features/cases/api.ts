// Cases feature — API hooks (G-01/02)
// All data sourced from backend; frontend renders only.
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { apiGet, apiPost } from '../../shared/api/client'

// ─── Domain types ─────────────────────────────────────────────────────────────

/** 案件底下的一個版本（後端按版本時序 created_at ASC 排好，前端不重排） */
export interface CaseVersionBrief {
  process_version_id: string
  worksheet_id: string
  version_no: string
  status: 'draft' | 'approved' | 'retired'
  total_tmu: number | null
  created_at: string
  approved_at: string | null
  owner_employee_no?: string | null
}

/**
 * 一筆＝一個「案件」（P1-A 聚合鍵＝ sku_id × model_label），
 * 平面欄位取自**代表版＝最新版**；歷史折疊資料在 `versions[]`。
 * 守則 §6：清單不再一版一列。
 */
export interface CaseOut {
  process_version_id: string
  worksheet_id: string
  version_no: string
  status: 'draft' | 'approved' | 'retired'
  site_id: string
  site_name: string
  product_id: string
  product_name: string
  sku_id: string
  sku_name: string
  process_name: string
  total_tmu: number | null
  created_at: string
  approved_at: string | null
  model_label: string | null
  /** 此案件的版本總數（>1 時清單顯示「N 版」徽章＋展開鈕） */
  version_count: number
  versions: CaseVersionBrief[]
  /** ADR-039 U5（加法）：代表版的建立者、最後編輯者與待辦 */
  created_by?: string | null
  /** ADR-047 5b（加法）：代表版的擁有者；NULL＝舊資料待 admin 指派 */
  owner_employee_no?: string | null
  last_edited_by?: string | null
  last_edited_at?: string | null
  distance_check_required?: boolean
  unmarked_count?: number
  open_draft_count?: number
}

export interface CasesListResponse {
  /** 案件數（P1-A 起語意已從「版本數」改為「案件數」） */
  total: number
  items: CaseOut[]
}

export type CaseStatus = 'draft' | 'approved' | 'retired' | ''

export interface AuditLogEntry {
  id: string
  entity_type: string
  entity_id: string
  action: string
  from_status: string | null
  to_status: string | null
  actor: string
  comment: string | null
  created_at: string
}

export interface AuditLogResponse {
  total: number
  items: AuditLogEntry[]
}

// ─── Query hooks ──────────────────────────────────────────────────────────────

export function useCases(params: {
  status?: CaseStatus; site_id?: string; limit?: number; offset?: number
  /** 只看我的（代表版由我建立或最後由我編輯） */
  mine?: boolean
  /** edited＝依最後編輯時間排序 */
  order?: 'created' | 'edited'
  /** false＝不查（例：沒有權限看的卡片） */
  enabled?: boolean
} = {}) {
  const searchParams = new URLSearchParams()
  if (params.mine) searchParams.set('mine', 'true')
  if (params.order) searchParams.set('order', params.order)
  if (params.status) searchParams.set('status', params.status)
  if (params.site_id) searchParams.set('site_id', params.site_id)
  if (params.limit != null) searchParams.set('limit', String(params.limit))
  if (params.offset != null) searchParams.set('offset', String(params.offset))
  const qs = searchParams.toString()
  const path = `/api/v2/cases${qs ? `?${qs}` : ''}`
  return useQuery({
    queryKey: ['cases', { ...params, enabled: undefined }],
    queryFn: () => apiGet<CasesListResponse>(path),
    enabled: params.enabled ?? true,
  })
}

/** 歷程不顯示的低價值紀錄（拖一下方塊就一筆）；資料仍保留在資料庫，審計查得到。 */
export const AUDIT_HIDDEN_ACTIONS = ['precedence_layout_save']

export function useCaseAuditLog(processVersionId: string | null, enabled = true) {
  return useQuery({
    queryKey: ['audit-log', 'process_version', processVersionId],
    queryFn: () =>
      apiGet<AuditLogResponse>(
        `/api/v2/audit-log?entity_type=process_version&entity_id=${encodeURIComponent(String(processVersionId))}${AUDIT_HIDDEN_ACTIONS.map((a) => `&exclude_action=${encodeURIComponent(a)}`).join('')}`
      ),
    enabled: enabled && !!processVersionId,
  })
}

// ─── Mutation hooks ───────────────────────────────────────────────────────────

export function useApproveWorksheet(worksheetId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => apiPost<unknown>(`/api/v2/worksheets/${worksheetId}/publish`),
    onSuccess: () => {
      // ADR-040 D2：核准時候選物件升格成主數據 → 候選清單與詞彙都要重讀
      qc.invalidateQueries({ queryKey: ['candidate-vocab', worksheetId] })
      qc.invalidateQueries({ queryKey: ['vocab'] })
      qc.invalidateQueries({ queryKey: ['cases'] })
      qc.invalidateQueries({ queryKey: ['worksheet-versions', worksheetId] })
      qc.invalidateQueries({ queryKey: ['worksheet', worksheetId] })
      qc.invalidateQueries({ queryKey: ['audit-log', 'process_version'] })
    },
  })
}

export function useRetireWorksheet(worksheetId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => apiPost<unknown>(`/api/v2/worksheets/${worksheetId}/retire`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['cases'] })
      qc.invalidateQueries({ queryKey: ['worksheet-versions', worksheetId] })
      qc.invalidateQueries({ queryKey: ['worksheet', worksheetId] })
      qc.invalidateQueries({ queryKey: ['audit-log', 'process_version'] })
    },
  })
}

// ─── 一份工時表的版本資訊（ADR-039 U4：步驟 4 用）──────────────────────────────

export interface WorksheetVersionSibling {
  version_no: string
  status: string
  worksheet_id: string | null
  is_current: boolean
  process_version_id?: string
  model_label?: string | null
}
export interface WorksheetVersions {
  worksheet_id: string
  version_no: string
  status: string
  sku_id: string
  process_version_id?: string
  model_label?: string | null
  versions: WorksheetVersionSibling[]
}

export const useWorksheetVersions = (worksheetId: string) =>
  useQuery({
    queryKey: ['worksheet-versions', worksheetId],
    queryFn: () => apiGet<WorksheetVersions>(`/api/v2/worksheets/${worksheetId}/versions`),
    enabled: !!worksheetId,
  })

/** 這一版是不是它的線別（SKU＋線別）的最新版：狀態流轉只能在最新版上（守則 §1）。後端以 coalesce(model_label, '') 聚合。 */
export function isLatestOfLine(v: WorksheetVersions | undefined): boolean {
  if (!v || !Array.isArray(v.versions)) return false
  const line = v.model_label ?? ''
  const same = v.versions.filter((x) => (x.model_label ?? '') === line)
  return same.length > 0 && same[same.length - 1].is_current
}
