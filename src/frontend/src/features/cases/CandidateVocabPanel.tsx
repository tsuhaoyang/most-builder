// 工時表頁步驟 4：這一版用到的候選物件（ADR-040 D2）。
//
// 候選物件只屬於這個 SKU；按「核准」時，工時表列上用到的升格成主數據（同名或同義詞相同的正式詞彙已存在就直接改指過去）。
// 只在編輯區草稿裡的候選要等寫入工時表後才會升格，所以列數與草稿數分開顯示。analyst 以上才看得到（含草稿）。
// 名稱相近的正式詞彙只是提示，要不要合併由 IE 決定；合併後候選的名稱記成該詞彙的同義詞。
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { apiGet, apiPost } from '../../shared/api/client'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import { dynKey } from '../wi-workbench/distance/DistancePanel'
import { draftsKey } from '../wi-workbench/drafts/api'
import { useWiStore } from '../wi-workbench/store'

export interface CandidateVocab {
  id: string
  kind: string
  name_zh: string
  name_en: string | null
  name_en_state: 'missing' | 'machine' | 'stale' | 'reviewed' | null
  candidate_source: string | null
  row_count: number
  draft_row_count: number
  similar: { id: string; name_zh: string; name_en: string | null }[]
}

const NV_OF_KIND: Record<string, 'obj' | 'from' | 'to' | 'component'> = { object: 'obj', from: 'from', to: 'to', component: 'component' }

interface TranslateResult {
  translated: { id: string; name_en: string }[]
  skipped: { id: string; reason: string }[]
  remaining: number
  ai_error: string | null
}

// 一次請求最多處理 40 個（後端限制）；remaining > 0 時再呼叫，最多連呼叫 5 輪，其餘留給使用者再按
const TRANSLATE_ROUNDS = 5

export function CandidateVocabPanel({ worksheetId, editable }: { worksheetId: string; editable: boolean }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const list = useQuery({
    queryKey: ['candidate-vocab', worksheetId],
    queryFn: () => apiGet<CandidateVocab[]>(`/api/v2/worksheets/${worksheetId}/candidate-vocab`),
  })
  const merge = useMutation({
    mutationFn: (v: { cand: CandidateVocab; into: string }) =>
      apiPost<unknown>(`/api/v2/vocab/${v.cand.id}/merge`, { into_vocab_id: v.into }),
    onSuccess: (_r, v) => {
      // 後端已把列改指正式詞彙；畫面上的列同步改，但不算使用者修改（未存檔狀態不變）
      const nvKey = NV_OF_KIND[v.cand.kind]
      if (nvKey) {
        const rows = useWiStore.getState().rows.map((r) =>
          r.nv[nvKey] === v.cand.id ? { ...r, nv: { ...r.nv, [nvKey]: v.into } } : r)
        useWiStore.setState({ rows })
      } else if (v.cand.kind === 'tool') {
        const rows = useWiStore.getState().rows.map((r) => (r.toolVocab === v.cand.id ? { ...r, toolVocab: v.into } : r))
        useWiStore.setState({ rows })
      }
      qc.invalidateQueries({ queryKey: ['candidate-vocab', worksheetId] })
      qc.invalidateQueries({ queryKey: ['vocab'] })
      qc.invalidateQueries({ queryKey: draftsKey(worksheetId) })
    },
  })

  const [note, setNote] = useState<{ done: number; skipped: number; more: number; error: string | null } | null>(null)
  const translate = useMutation({
    mutationFn: async (ids: string[]) => {
      let done = 0
      let skipped = 0
      let more = 0
      let error: string | null = null
      let todo = ids
      for (let round = 0; round < TRANSLATE_ROUNDS && todo.length; round += 1) {
        const r = await apiPost<TranslateResult>('/api/v2/vocab/translate-names', { ids: todo })
        done += r.translated.length
        skipped += r.skipped.length
        error = r.ai_error
        const handled = new Set([...r.translated.map((x) => x.id), ...r.skipped.map((x) => x.id)])
        todo = todo.filter((i) => !handled.has(i))
        more = r.remaining
        if (error || !r.translated.length) break
      }
      return { done, skipped, more, error }
    },
    onSuccess: (r) => {
      setNote(r)
      qc.invalidateQueries({ queryKey: ['candidate-vocab', worksheetId] })
      qc.invalidateQueries({ queryKey: ['vocab'] })
    },
  })

  const items = Array.isArray(list.data) ? list.data : []
  // 工具不翻（LB 匯出用英文名產生工具 ID，未覆核的機器譯名不能進去）
  const missing = items.filter((c) => c.name_en_state === 'missing' && c.kind !== 'tool').map((c) => c.id)
  return (
    <div className="space-y-2" data-testid="candidate-vocab">
      <h2 className="font-semibold">{t('cases.candidates.title')}</h2>
      <p className="text-xs text-slate-500">{t('cases.candidates.hint')}</p>
      {editable && missing.length > 0 && (
        <div className="flex items-center gap-2 text-sm">
          <button type="button" className="rounded border px-2 py-0.5 text-xs disabled:opacity-40" data-testid="candidate-translate"
            disabled={translate.isPending} onClick={() => translate.mutate(missing)}>
            {translate.isPending ? t('cases.candidates.translating') : t('cases.candidates.translate')}
          </button>
        </div>
      )}
      {note && (
        <div className="text-xs text-slate-600" data-testid="candidate-translate-note" role="status">
          {note.error
            ? t(dynKey(i18n, 'cases.candidates.aiError', note.error))
            : note.done + note.skipped + note.more === 0
              ? t('cases.candidates.translateNone')
              : null}
          {!note.error && note.done > 0 && <div>{t('cases.candidates.translateDone', { count: note.done })}</div>}
          {note.skipped > 0 && <div>{t('cases.candidates.translateSkipped', { count: note.skipped })}</div>}
          {note.more > 0 && <div>{t('cases.candidates.translateMore', { count: note.more })}</div>}
        </div>
      )}
      {items.some((c) => c.name_en_state === 'machine' || c.name_en_state === 'stale') && (
        <p className="text-xs text-slate-500">{t('cases.candidates.reviewHint')}</p>
      )}
      {list.isError && <p className="text-sm text-red-600">{resolveErrorMessage(list.error, i18n)}</p>}
      {!list.isLoading && !items.length && <p className="text-sm text-slate-500" data-testid="candidate-vocab-empty">{t('cases.candidates.none')}</p>}
      {items.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">{t('cases.candidates.colKind')}</th>
              <th>{t('cases.candidates.colName')}</th>
              <th>{t('cases.candidates.colSource')}</th>
              <th>{t('cases.candidates.colRows')}</th>
              <th>{t('cases.candidates.colDrafts')}</th>
              <th>{t('cases.candidates.colSimilar')}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((c) => (
              <tr key={c.id} className="border-t" data-testid={`candidate-${c.id}`}>
                <td className="py-1">{t(dynKey(i18n, 'cases.candidates.kind', c.kind))}</td>
                <td>
                  {c.name_zh}{c.name_en ? <span className="text-slate-400"> / {c.name_en}</span> : null}
                  {c.name_en_state && c.name_en_state !== 'reviewed' && (
                    <span className="ml-1 rounded bg-amber-50 px-1 text-[10px] text-amber-700" data-testid={`candidate-state-${c.id}`}>
                      {t(dynKey(i18n, 'cases.candidates.nameState', c.name_en_state))}
                    </span>
                  )}
                </td>
                <td>{c.candidate_source ? t(dynKey(i18n, 'cases.candidates.source', c.candidate_source)) : '—'}</td>
                <td>{c.row_count}</td>
                <td>{c.draft_row_count}</td>
                <td className="space-x-2">
                  {!c.similar.length && <span className="text-slate-400">—</span>}
                  {c.similar.map((s) => (
                    <span key={s.id} className="inline-flex items-center gap-1">
                      <span>{s.name_zh}</span>
                      {editable && (
                        <button type="button" className="text-xs text-sky-700 underline disabled:opacity-40"
                          data-testid={`candidate-merge-${c.id}-${s.id}`} disabled={merge.isPending}
                          onClick={() => merge.mutate({ cand: c, into: s.id })}>
                          {t('cases.candidates.merge')}
                        </button>
                      )}
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {merge.isError && <p className="text-sm text-red-600" role="alert">{resolveErrorMessage(merge.error, i18n)}</p>}
    </div>
  )
}
