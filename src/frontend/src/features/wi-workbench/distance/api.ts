// 區域、DSX 同步、物件歸區、距離建議與設定（ADR-038 D5；後端 W7a／W7b）。型別取自 api.d.ts。
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../../../shared/api/client'
import type { components } from '../../../shared/types/api'
import { rereadWorksheet } from '../useSaveWorkspace'

type S = components['schemas']
export type ZoneCategory = S['ZoneCategoryOut']
export type LayoutZone = S['LayoutZoneOut']
export type LayoutVersion = S['LayoutVersionOut']
export type LayoutVersionList = S['LayoutVersionListOut']
export type LayoutDetail = S['LayoutDetailOut']
export type WorksheetLayout = S['WorksheetLayoutOut']
export type LayoutSession = S['LayoutSessionOut']
export type CaptureResult = S['CaptureOut']
export type RepinResult = S['RepinOut']
export type ObjectZones = S['ObjectZoneListOut']
export type WorksheetObjects = S['WorksheetObjectsOut']
export type Suggestions = S['DistanceSuggestionListOut']
export type Suggestion = S['DistanceSuggestionOut']
export type DistanceSettings = S['DistanceSettingsOut']

export const keys = {
  categories: ['zone-categories'] as const,
  wsLayout: (ws: string) => ['worksheet-layout', ws] as const,
  wsLayouts: (ws: string) => ['worksheet-layouts', ws] as const,
  objectZones: (ws: string) => ['object-zones', ws] as const,
  wsObjects: (ws: string) => ['worksheet-objects', ws] as const,
  suggestions: (ws: string) => ['distance-suggestions', ws] as const,
  settings: ['distance-settings'] as const,
}

export const useCategories = () =>
  useQuery({ queryKey: keys.categories, queryFn: () => apiGet<ZoneCategory[]>('/api/v2/zone-categories') })

export const useWorksheetObjects = (ws: string) =>
  useQuery({ queryKey: keys.wsObjects(ws), queryFn: () => apiGet<WorksheetObjects>(`/api/v2/worksheets/${ws}/objects`), enabled: !!ws })

/** 已寫入列用到、還沒歸區的物件：手不歸區；零件只有當目標物（去它放的地方拿）才要歸區。 */
export const unzonedObjects = <T extends WorksheetObjects['objects'][number]>(xs: readonly T[]): T[] =>
  xs.filter((o) => o.kind !== 'hand' && !o.zone_id && (o.kind !== 'part' || o.roles.includes('object')))

/** 這份工時表釘住的設置版本（ADR-041 §3.5 修訂、ADR-047）；還沒釘（沒有設置）時 layout 為 null，GET 不會自動釘版。 */
export const useWorksheetLayout = (ws: string) =>
  useQuery({ queryKey: keys.wsLayout(ws), queryFn: () => apiGet<WorksheetLayout>(`/api/v2/worksheets/${ws}/layout`), enabled: !!ws })

/** 這份工時表版本自己的設置版本清單（ADR-047 D1）；別份工時表的不會出現。 */
export const useWorksheetLayouts = (ws: string) =>
  useQuery({ queryKey: keys.wsLayouts(ws), queryFn: () => apiGet<LayoutVersionList>(`/api/v2/worksheets/${ws}/layouts`), enabled: !!ws })

export const useSuggestions = (ws: string) =>
  useQuery({ queryKey: keys.suggestions(ws), queryFn: () => apiGet<Suggestions>(`/api/v2/worksheets/${ws}/distance-suggestions`), enabled: !!ws })

export const useDistanceSettings = () =>
  useQuery({ queryKey: keys.settings, queryFn: () => apiGet<DistanceSettings>('/api/v2/modeling-policy/distance-settings') })

function useInvalidating<TIn, TOut>(fn: (i: TIn) => Promise<TOut>, invalidate: (qc: ReturnType<typeof useQueryClient>) => void) {
  const qc = useQueryClient()
  return useMutation({ mutationFn: fn, onSettled: () => invalidate(qc) })
}

export function useZoneMutations(ws: string) {
  const refresh = (qc: ReturnType<typeof useQueryClient>) => {
    void qc.invalidateQueries({ queryKey: keys.objectZones(ws) })
    void qc.invalidateQueries({ queryKey: keys.wsObjects(ws) })
    // ADR-040 V3：步驟 1 的物件歸區清單也跟著歸區變
    void qc.invalidateQueries({ queryKey: ['worksheet-draft-objects', ws] })
  }
  return {
    assign: useInvalidating((items: Array<{ vocab_item_id: string; zone_id: string | null }>) =>
      apiPut<ObjectZones>(`/api/v2/worksheets/${ws}/object-zones`, { items }), refresh),
    // ADR-043 D2：多個治具區時，零件在產品上的座標用哪一個
    defaultFixture: useInvalidating((zoneId: string | null) =>
      apiPut<{ worksheet_id: string; default_fixture_zone_id: string | null }>(
        `/api/v2/worksheets/${ws}/default-fixture`, { zone_id: zoneId }), refresh),
    // ADR-043 D1：改物件類別（候選；正式詞彙在主數據頁由 approver 改）。歸區不符時要帶 clear 才清
    setKind: useInvalidating((b: { id: string; kind: string; clear: boolean }) =>
      apiPatch<{ id: string; kind: string }>(`/api/v2/vocab/${b.id}`, { kind: b.kind, clear_conflicting_zones: b.clear }),
    (qc) => {
      refresh(qc)
      // 已核准版本用到時會另建新物件、草稿改指新的（ADR-043）：草稿與詞彙都要重讀
      void qc.invalidateQueries({ queryKey: ['vocab'] })
      void qc.invalidateQueries({ queryKey: ['worksheet-drafts', ws] })
      void qc.invalidateQueries({ queryKey: ['candidate-vocab', ws] })
      void qc.invalidateQueries({ queryKey: ['work-rows', ws] })
    }),
  }
}

/** 工時表版本的設置：DSX session、擷取（成功後後端自動釘到新版）、手動改用自己名下的版本（ADR-047 D1、D5）。 */
export function useLayoutMutations(ws: string) {
  const refresh = (qc: ReturnType<typeof useQueryClient>) => {
    void qc.invalidateQueries({ queryKey: keys.wsLayouts(ws) })
    void qc.invalidateQueries({ queryKey: keys.wsLayout(ws) })
    void qc.invalidateQueries({ queryKey: keys.objectZones(ws) })
    void qc.invalidateQueries({ queryKey: keys.wsObjects(ws) })
    void qc.invalidateQueries({ queryKey: keys.suggestions(ws) })
    void qc.invalidateQueries({ queryKey: ['worksheet-draft-objects', ws] })
  }
  return {
    open: useInvalidating((b: { mode: 'edit' | 'view'; layout_version_id?: string | null }) =>
      apiPost<LayoutSession>(`/api/v2/worksheets/${ws}/layout-sessions`, b), () => undefined),
    close: useInvalidating((sessionId: string) =>
      apiDelete(`/api/v2/worksheets/${ws}/layout-sessions/${encodeURIComponent(sessionId)}`), () => undefined),
    capture: useInvalidating((sessionId: string) =>
      apiPost<CaptureResult>(`/api/v2/worksheets/${ws}/layouts/capture`, { session_id: sessionId }), refresh),
    repin: useInvalidating((layoutVersionId: string) =>
      apiPost<RepinResult>(`/api/v2/worksheets/${ws}/layout-version`, { layout_version_id: layoutVersionId }), refresh),
  }
}

export function useDistanceMutations(ws: string) {
  const qc = useQueryClient()
  return {
    compute: useMutation({
      mutationFn: () => apiPost<Suggestions>(`/api/v2/worksheets/${ws}/distance-suggestions/compute`),
      onSuccess: (data) => qc.setQueryData(keys.suggestions(ws), data),
    }),
    apply: useMutation({
      mutationFn: (b: { base_revision: number; computed_at: string; wi_row_ids: string[] }) =>
        apiPost<{ revision_no?: number; rows: Array<{ wi_row_id: string }> }>(
          `/api/v2/worksheets/${ws}/distance-suggestions/apply`, b),
      onSettled: (_out, error) => {
        void qc.invalidateQueries({ queryKey: keys.suggestions(ws) })
        // 讀回新內容才算做完（工時表頁到這時才解鎖）
        return error ? qc.invalidateQueries({ queryKey: ['worksheet', ws] }) : rereadWorksheet(qc, ws)
      },
    }),
    publishSettings: useMutation({
      mutationFn: (b: S['DistanceSettingsIn']) =>
        apiPost<DistanceSettings>('/api/v2/modeling-policy/distance-settings', b),
      onSuccess: (data) => qc.setQueryData(keys.settings, data),
    }),
  }
}
