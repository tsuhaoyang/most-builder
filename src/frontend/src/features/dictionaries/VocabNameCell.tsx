// 詞彙名稱（中文／英文）的顯示與手填（Howard 2026-12-17：翻不出來要有地方讓人填）。
// - 中文名是機器從英文原名翻的 → 標「中文：機器翻譯、待覆核」，可按「確認中文」（不改字，只記人看過）或直接改。
// - 英文名狀態沿用英文覆核的判準（待翻譯／機器翻譯、待覆核／未覆核…）；英文的正式覆核仍在「英文覆核」分頁。
// 存檔走 PATCH /vocab/{id}；改中文名或確認中文都會清掉機器翻譯的標示（後端）。
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { apiPatch } from '../../shared/api/client'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import { dynKey } from '../wi-workbench/distance/DistancePanel'

export interface VocabNames {
  id: string
  name_zh: string
  name_en: string | null
  name_en_state?: string | null
  name_zh_machine?: boolean
}

export function VocabNameCell({ item, editable, onSaved }: { item: VocabNames; editable: boolean; onSaved?: (name: string) => void }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [zh, setZh] = useState(item.name_zh)
  const [en, setEn] = useState(item.name_en ?? '')
  const save = useMutation({
    mutationFn: (body: { name_zh?: string; name_en?: string | null; confirm_name_zh?: boolean }) =>
      apiPatch(`/api/v2/vocab/${item.id}`, body),
    onSuccess: (_r, body) => {
      setEditing(false)
      onSaved?.(body.name_zh ?? item.name_zh)
      // 詞彙清單在好幾個畫面各有快取（主數據、工時表的詞彙、候選物件）：一起重讀
      for (const key of ['vocab-items', 'vocab', 'candidate-vocab']) qc.invalidateQueries({ queryKey: [key] })
    },
  })
  const start = () => { setZh(item.name_zh); setEn(item.name_en ?? ''); setEditing(true) }
  if (editing) {
    return (
      <span className="inline-flex flex-wrap items-center gap-1" data-testid={`vocab-name-edit-${item.id}`}>
        <input className="w-36 rounded border px-1 py-0.5 text-sm" value={zh} maxLength={200}
          aria-label={t('vocabName.zhLabel')} placeholder={t('vocabName.zhLabel')} data-testid={`vocab-name-zh-${item.id}`}
          onChange={e => setZh(e.target.value)} />
        <input className="w-36 rounded border px-1 py-0.5 text-sm" value={en} maxLength={200}
          aria-label={t('vocabName.enLabel')} placeholder={t('vocabName.enLabel')} data-testid={`vocab-name-en-${item.id}`}
          onChange={e => setEn(e.target.value)} />
        <button type="button" className="rounded bg-blue-600 px-2 py-0.5 text-xs text-white disabled:opacity-40"
          disabled={!zh.trim() || save.isPending} data-testid={`vocab-name-save-${item.id}`}
          onClick={() => {
            // 只送有改的欄位：只改英文名不算看過機器翻的中文（中文的「待覆核」標示保留）
            const body: { name_zh?: string; name_en?: string | null } = {}
            if (zh.trim() !== item.name_zh) body.name_zh = zh.trim()
            if ((en.trim() || null) !== (item.name_en ?? null)) body.name_en = en.trim() || null
            if (Object.keys(body).length) save.mutate(body)
            else setEditing(false)
          }}>{t('vocabName.save')}</button>
        <button type="button" className="text-xs text-slate-500 underline" onClick={() => setEditing(false)}>{t('vocabName.cancel')}</button>
        {save.isError && <span className="text-xs text-red-600" role="alert">{resolveErrorMessage(save.error, i18n)}</span>}
      </span>
    )
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span>{item.name_zh}</span>
      {item.name_zh_machine && (
        <span className="rounded bg-amber-50 px-1 text-[10px] text-amber-700" data-testid={`vocab-zh-machine-${item.id}`}>
          {t('vocabName.zhMachine')}
        </span>
      )}
      <span className="text-slate-400">/ {item.name_en ?? '—'}</span>
      {item.name_en_state && item.name_en_state !== 'reviewed' && item.name_en_state !== 'original' && (
        <span className="rounded bg-amber-50 px-1 text-[10px] text-amber-700" data-testid={`vocab-en-state-${item.id}`}>
          {t(dynKey(i18n, 'cases.candidates.nameState', item.name_en_state))}
        </span>
      )}
      {editable && item.name_zh_machine && (
        <button type="button" className="text-xs text-sky-700 underline disabled:opacity-40" disabled={save.isPending}
          data-testid={`vocab-zh-confirm-${item.id}`} onClick={() => save.mutate({ confirm_name_zh: true })}>
          {t('vocabName.confirmZh')}
        </button>
      )}
      {editable && (
        <button type="button" className="text-xs text-sky-700 underline" data-testid={`vocab-name-edit-btn-${item.id}`}
          onClick={start}>{t('vocabName.edit')}</button>
      )}
    </span>
  )
}
