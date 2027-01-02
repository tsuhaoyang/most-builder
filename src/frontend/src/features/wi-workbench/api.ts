import { useEffect, useMemo, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { apiGet, apiPost, apiPut } from '../../shared/api/client'
import type { ABand } from './cycle'
import { useWorkspace } from '../../shared/workspace'
import { useWorksheetVersions } from '../cases/api'
import type { NlDraftResponse, ReviewBatchIn, ReviewBatchOut } from './aiTypes'

export type { NlDraftResponse, ReviewBatchIn, ReviewBatchOut }

export interface RuleOption { code: string; label: string; label_en?: string }
export interface GOption extends RuleOption { modifier_key: string | null; requires_modifier: boolean }
export interface PAddon extends RuleOption { needs_precision: boolean }
export interface MVerb extends RuleOption { pricing_kind: string }
export interface XOption extends RuleOption { mode: string }
export interface RuleSetOptions {
  code: string; multiplier: number
  a_bands: { reach: ABand[]; twist: ABand[]; foot: ABand[] }
  b: RuleOption[]; g: GOption[]; p_bases: RuleOption[]; p_addons: PAddon[]
  m_verbs: MVerb[]; x: XOption[]; i: RuleOption[]
}
/** status＝candidate：只屬於這個 SKU 的候選物件，核准時才升格成主數據（ADR-040 D2） */
export interface Vocab { id: string; kind: string; name_zh: string; name_en?: string | null; status?: 'active' | 'candidate' }
export interface Template { id: string; name_zh: string; seq_kind: string; cycle_template: unknown; status: string }
export interface CalcResult { seq: string; total_tmu: number; total_seconds: number; tech_line: string }

// code 必填且無預設（ADR-023 §3.5）：預設值會讓 UI 在 active 未載入時靜默用錯版本計算。
// 呼叫端請傳 `useActiveRuleSetCode()`；未載入時為 undefined → query 停用。
export const useRuleSetOptions = (code: string | undefined) =>
  useQuery({
    queryKey: ['ruleopts', code],
    queryFn: () => apiGet<RuleSetOptions>(`/api/v2/rule-sets/${code}/options`),
    enabled: !!code,
  })

/** 詞彙（ADR-040 D2）：帶工時表所屬的 SKU，一併取回這個 SKU 的候選物件。SKU 還不知道時只取正式主數據。 */
export const useVocab = () => {
  const activeWs = useWorkspace(s => s.activeWs)
  const { data: v } = useWorksheetVersions(activeWs)
  const skuId = v?.sku_id ?? ''
  return useQuery({
    queryKey: ['vocab', skuId],
    queryFn: () => apiGet<Vocab[]>(skuId ? `/api/v2/vocab?sku_id=${encodeURIComponent(skuId)}` : '/api/v2/vocab'),
  })
}

/**
 * 解析與匯入會在後端建出新的候選物件（ADR-040 D2），畫面上的詞彙清單是先前讀的，組預覽句時會缺名字。
 * 給定畫面上用到的詞彙 id：有清單裡沒有的就重讀一次（同一組缺的 id 只重讀一次，避免讀不到時一直重試）。
 */
export function useEnsureVocab(ids: readonly (string | null | undefined)[]) {
  const qc = useQueryClient()
  const { data: vocab, isFetching } = useVocab()
  const asked = useRef('')
  const missing = useMemo(() => {
    if (!vocab) return ''
    const have = new Set(vocab.map(v => v.id))
    return [...new Set(ids.filter((x): x is string => !!x && !have.has(x)))].sort().join(',')
  }, [ids, vocab])
  useEffect(() => {
    if (!missing || isFetching || asked.current === missing) return
    asked.current = missing
    void qc.invalidateQueries({ queryKey: ['vocab'] })
  }, [missing, isFetching, qc])
}

/** 在工時表裡新增物件：建成這個 SKU 的候選（同名正式詞彙或候選已存在就回它）。 */
export const useCreateCandidateVocab = () => {
  const qc = useQueryClient()
  const activeWs = useWorkspace(s => s.activeWs)
  const { data: v } = useWorksheetVersions(activeWs)
  return useMutation({
    mutationFn: (body: { kind: string; name_zh: string }) =>
      apiPost<Vocab>('/api/v2/vocab', v?.sku_id ? { ...body, candidate_sku_id: v.sku_id } : body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['vocab'] }),
  })
}

export const useTemplates = () =>
  useQuery({ queryKey: ['templates'], queryFn: () => apiGet<Template[]>('/api/v2/motion-templates') })

// 後端權威計算：前端不自算 TMU
export const useCalculate = () =>
  // 試算不改資料：離線時等連線恢復自動算完
  useMutation({ networkMode: 'online', mutationFn: (cycle: unknown) => apiPost<CalcResult>('/api/v2/minimost/calculate', cycle) })

export interface SaveResult {
  worksheet_id: string
  status: string
  total_tmu: number
  rows: unknown[]
  revision_no?: number
  content_hash?: string | null
}
export const useSaveWorksheet = (wsId: string) =>
  useMutation({ mutationFn: (body: unknown) => apiPut<SaveResult>(`/api/v2/worksheets/${wsId}`, body) })

// 讀回整份 worksheet（切換版本 / 開啟時載入；後端權威）
export interface WsReadRow {
  wi_row_id: string
  seq_no: number
  hand: string | null
  sub_activity: string | null
  key_parts: string | null
  object_vocab_id: string | null
  from_vocab_id: string | null
  to_vocab_id: string | null
  tool_vocab_id: string | null
  component_vocab_id?: string | null
  frequency: number
  simo_group_id: string | null
  wi_group: string | null
  /** ADR-038 D6：距離狀態（confirmed｜manual｜not_applicable｜null） */
  distance_status?: 'confirmed' | 'manual' | 'not_applicable' | null
  /** 標「無距離」時清掉的距離（最近一次存檔時的紀錄；格位 → 公分）；沒有紀錄是 null */
  cleared_distance?: Partial<Record<'a0' | 'a3' | 'm3' | 'a6', number[]>> | null
  /** v2_0064：原話（唯讀；存檔不帶） */
  source_text?: string | null
  source_group_key?: string | null
  source_row_no?: number | null
  /** F-03b §2 provenance — nullable 軟參考（非 FK） */
  source_module_id: string | null
  source_module_version: number | null
  cycle: {
    seq_kind: string
    total_tmu: number
    total_seconds: number
    narrative: string | null
    /** ADR-032：語言中立 API 並列回傳英文敘述，由前端依 locale 選欄 */
    narrative_en: string | null
    /** 原始 CycleIn JSON（後端權威）— apply-back 時整包回傳 */
    slot_inputs: unknown
    /** 計算時使用的 rule-set UUID（apply-back 回傳給後端） */
    rule_set_id: string
  } | null
  level: {
    coefficient: number
    ascription: string | null
    level: string | null
    countersignature: string | null
    parent_countersignature: string | null
    order: number | null
    number: string | null
    number_count: number | null
  } | null
  /** ADR-035 D7 LB 標記層；read_worksheet 加法輸出。作業版 hydrate 還原（F1） */
  lb_tags: {
    worker_cub: string | null
    offline: boolean
    segment: string | null
    station_pin: number | null
    is_general: boolean
    general_role: string | null
    merge_lock: boolean
    action_type: string | null
    machine_unattended: boolean | null
  } | null
}
/**
 * ADR-023 §3.4-4：工序表建立時凍結的 default rule-set 快照的**現況**狀態。
 * 純顯示層——供警示徽章判斷「本工序表是否基於已下架版本」；不進計算路徑
 * （回放仍由各列 cycle.rule_set_id 決定）。default_rule_set_id 為 NULL → 整欄 null。
 */
export interface DefaultRuleSetInfo { code: string; status: 'draft' | 'published' | 'retired'; is_active: boolean }
export interface WsRead {
  worksheet_id: string
  status: string
  total_tmu: number
  rows: WsReadRow[]
  default_rule_set: DefaultRuleSetInfo | null
  revision_no?: number
  content_hash?: string | null
  /** ADR-038 D6：true＝核准需每列都有距離狀態 */
  distance_check_required?: boolean
}
export const useWorksheet = (wsId: string) =>
  useQuery({ queryKey: ['worksheet', wsId], queryFn: () => apiGet<WsRead>(`/api/v2/worksheets/${wsId}`), refetchOnWindowFocus: false, enabled: !!wsId })

// ── WI AI（L3）────────────────────────────────────────────────────────────────
export const useNlDraft = () =>
  useMutation({
    mutationFn: (body: {
      text: string
      rule_set_code: string
      worksheet_id?: string | null
      context?: {
        station_hint?: string | null
        available_tools?: string[]
        available_locations?: string[]
      }
    }) => apiPost<NlDraftResponse>('/api/v2/worksheets/nl-draft', body),
  })

export const usePostReviews = () =>
  useMutation({
    mutationFn: ({ runId, body }: { runId: string; body: ReviewBatchIn }) =>
      apiPost<ReviewBatchOut>(`/api/v2/nl-drafts/${runId}/reviews`, body),
  })
