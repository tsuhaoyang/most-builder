// 工時表列的作業名稱、子動作的譯文（翻譯記憶；ADR-040 D4 V5、追記二）：中文原文的英文、英文原文的中文。
// 只讀：翻譯由後端背景 worker 做，覆核在「英文覆核」分頁。譯文只供顯示、不進 TMU。
// 只顯示和介面語言相同的譯文（中文介面看英文原文的中文；英文介面看中文原文的英文）；和原文一樣的（型號等）不顯示。
import { useQuery } from '@tanstack/react-query'
import { apiGet } from '../../shared/api/client'

export type TextState = 'missing' | 'machine' | 'unverified' | 'stale' | 'reviewed'
export interface TextTranslation { source_text: string; target_text: string | null; state: TextState; target_lang?: 'en' | 'zh' }

export const textTranslationsKey = (ws: string | null) => ['wi-text-translations', ws] as const

/** 原文 → 介面語言的譯文與狀態。還沒登記、還沒翻、或譯文不是介面語言的句子不在 Map 裡。 */
export function useTextTranslations(worksheetId: string | null, uiLang: string) {
  const want = uiLang.startsWith('zh') ? 'zh' : 'en'
  return useQuery({
    queryKey: textTranslationsKey(worksheetId),
    select: (m: Map<string, TextTranslation>) => new Map([...m].filter(([src, x]) =>
      (x.target_lang ?? 'en') === want && x.target_text !== src)),
    enabled: !!worksheetId,
    // 翻譯在背景跑：每分鐘重讀一次就夠
    refetchInterval: 60_000,
    queryFn: async () => {
      const list = await apiGet<TextTranslation[]>(`/api/v2/worksheets/${worksheetId}/text-translations`)
      return new Map((Array.isArray(list) ? list : []).map((x) => [x.source_text, x]))
    },
  })
}
