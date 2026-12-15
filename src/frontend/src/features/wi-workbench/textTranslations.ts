// 工時表列的作業名稱、子動作的英文（翻譯記憶；ADR-040 D4 V5）。
// 只讀：翻譯由後端背景 worker 做，覆核在「英文覆核」分頁。英文只供顯示，權威是中文，不進 TMU。
import { useQuery } from '@tanstack/react-query'
import { apiGet } from '../../shared/api/client'

export type TextState = 'missing' | 'machine' | 'unverified' | 'stale' | 'reviewed'
export interface TextTranslation { source_text: string; target_text: string | null; state: TextState }

export const textTranslationsKey = (ws: string | null) => ['wi-text-translations', ws] as const

/** 中文原文 → 英文與狀態。還沒登記或還沒翻的句子不在 Map 裡，或 target_text 為 null。 */
export function useTextTranslations(worksheetId: string | null) {
  return useQuery({
    queryKey: textTranslationsKey(worksheetId),
    enabled: !!worksheetId,
    // 翻譯在背景跑：每分鐘重讀一次就夠
    refetchInterval: 60_000,
    queryFn: async () => {
      const list = await apiGet<TextTranslation[]>(`/api/v2/worksheets/${worksheetId}/text-translations`)
      return new Map((Array.isArray(list) ? list : []).map((x) => [x.source_text, x]))
    },
  })
}
