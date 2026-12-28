// 另存新版（已核准／已退役的工時表頁頂）：從這一版複製成新草稿（POST /worksheets/{id}/clone，列、cycle、level 一起複製）。
// 工作站設置二選一：沿用（預設）或從 DSX 預設工作站重新開始（ADR-047 D3）；沒有設置時不顯示選項。
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useCloneWorksheet } from '../catalog/api'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'

export function SaveAsModal({ worksheetId, skuId, versionNo, hasLayout, onClose, onCloned }: {
  worksheetId: string
  skuId: string
  versionNo: string
  hasLayout: boolean
  onClose: () => void
  onCloned: (r: { new_worksheet_id: string; version_no: string; status: string }) => void
}) {
  const { t, i18n } = useTranslation()
  const clone = useCloneWorksheet()
  const [mode, setMode] = useState<'carry' | 'fresh'>('carry')
  const [err, setErr] = useState<string | null>(null)
  const go = async () => {
    setErr(null)
    try {
      onCloned(await clone.mutateAsync({ worksheetId, skuId, layoutMode: hasLayout ? mode : 'carry' }))
    } catch (e) { setErr(resolveErrorMessage(e, i18n)) }
  }
  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4" onClick={onClose}>
      <div className="bg-white rounded-xl shadow-xl w-full max-w-md p-5 space-y-3" role="dialog" aria-modal="true"
        aria-labelledby="save-as-title" data-testid="save-as-modal" onClick={(e) => e.stopPropagation()}>
        <h2 id="save-as-title" className="font-semibold text-slate-800">{t('cases.saveAs.title')}</h2>
        <p className="text-sm text-slate-600">{t('cases.saveAs.hint', { v: versionNo })}</p>
        {hasLayout ? (
          <fieldset className="space-y-1 text-sm" data-testid="new-ws-layout-mode">
            <legend className="text-xs text-slate-500">{t('cases.newCase.layoutMode.legend')}</legend>
            {(['carry', 'fresh'] as const).map((m) => (
              <label key={m} className="flex items-start gap-2">
                <input type="radio" name="save-as-layout-mode" className="mt-1" checked={mode === m}
                  onChange={() => setMode(m)} data-testid={`save-as-layout-${m}`} />
                <span>
                  <span className="text-slate-800">{t(`cases.newCase.layoutMode.${m}`)}</span>
                  <span className="block text-xs text-slate-500">{t(`cases.newCase.layoutMode.${m}Hint`)}</span>
                </span>
              </label>
            ))}
          </fieldset>
        ) : (
          <p className="text-xs text-slate-500">{t('cases.newCase.layoutMode.none')}</p>
        )}
        {err && <p className="text-sm text-red-600" role="alert" data-testid="save-as-error">{err}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="px-3 py-1.5 border rounded text-sm hover:bg-slate-50">{t('cases.newCase.cancel')}</button>
          <button type="button" disabled={clone.isPending} onClick={go} data-testid="save-as-go"
            className="px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 disabled:opacity-40">
            {clone.isPending ? t('cases.detail.processing') : t('cases.saveAs.go')}
          </button>
        </div>
      </div>
    </div>
  )
}
