// 匯出動作（WI 預覽、Excel、LB CSV、報表、送 LB API）。ADR-039 U4：從清單詳情移到工時表頁步驟 4。
import { useState } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { apiGet } from '../../shared/api/client'
import { TMU_SEC } from '../../shared/config'
import { downloadExcel, downloadCsv, useLbApi, type WiPreview } from '../export/api'

interface ExportActionsProps {
  worksheetId: string
}

export function ExportActions({ worksheetId }: ExportActionsProps) {
  const { t } = useTranslation()
  const [preview, setPreview] = useState<WiPreview | null>(null)
  const [previewState, setPreviewState] = useState<'idle' | 'loading' | 'error'>('idle')
  const [previewError, setPreviewError] = useState('')
  const lbApi = useLbApi(worksheetId)
  const [lbResult, setLbResult] = useState('')

  const handlePreview = async () => {
    setPreviewState('loading')
    try {
      const data = await apiGet<WiPreview>(`/api/v2/worksheets/${worksheetId}/export/wi-preview`)
      setPreview(data)
      setPreviewState('idle')
    } catch (e) {
      setPreviewError((e as Error).message)
      setPreviewState('error')
    }
  }

  return (
    <div>
      <h3 className="font-semibold text-sm text-slate-700 mb-2">{t('cases.exportPanel.title')}</h3>
      <div className="flex flex-wrap gap-2">
        <button
          disabled={previewState === 'loading'}
          onClick={handlePreview}
          className="px-3 py-1.5 bg-slate-600 text-white rounded text-sm disabled:opacity-40 hover:bg-slate-700 transition-colors"
        >
          {previewState === 'loading' ? t('cases.exportPanel.loading') : t('cases.exportPanel.wiPreview')}
        </button>
        <button
          onClick={() => downloadExcel(worksheetId)}
          className="px-3 py-1.5 bg-emerald-600 text-white rounded text-sm hover:bg-emerald-700 transition-colors"
        >
          {t('cases.exportPanel.downloadExcel')}
        </button>
        <button
          onClick={() => downloadCsv(worksheetId)}
          className="px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 transition-colors"
        >
          {t('cases.exportPanel.downloadCsv')}
        </button>
        <button
          onClick={() => window.open(`/api/v2/worksheets/${worksheetId}/export/report.xlsx`, '_blank')}
          className="px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 transition-colors"
        >
          {t('cases.exportPanel.downloadReport')}
        </button>
        <button
          disabled={lbApi.isPending}
          onClick={() =>
            lbApi.mutate(undefined, {
              onSuccess: (r) => setLbResult(JSON.stringify(r, null, 2)),
              onError: (e) => setLbResult(t('cases.exportPanel.lbFailed', { message: (e as Error).message })),
            })
          }
          className="px-3 py-1.5 bg-violet-600 text-white rounded text-sm disabled:opacity-40 hover:bg-violet-700 transition-colors"
        >
          {t('cases.exportPanel.sendLbApi')}
        </button>
      </div>
      {previewState === 'error' && (
        <p className="mt-2 text-sm text-red-600">{t('cases.exportPanel.previewFailed', { message: previewError })}</p>
      )}
      {preview && previewState !== 'error' && (
        <div className="mt-2 space-y-2" data-testid="wi-preview-rows">
          <p className="text-sm text-slate-600">
            <Trans
              i18nKey="cases.exportPanel.summary"
              components={{ b: <b className="text-emerald-600" /> }}
              values={{
                count: preview.rows.length,
                tmu: preview.total_tmu,
                seconds: (preview.total_tmu * TMU_SEC).toFixed(2),
                status: preview.status,
              }}
            />
          </p>
          {preview.rows.length > 0 && (
            <div className="max-h-72 overflow-auto border-y">
              <table className="w-full text-xs">
                <thead className="sticky top-0 bg-slate-100 text-left text-slate-500">
                  <tr>
                    <th className="w-12 px-2 py-1.5">{t('cases.exportPanel.thStep')}</th>
                    <th className="px-2 py-1.5">{t('cases.exportPanel.thContent')}</th>
                    <th className="px-2 py-1.5">METHOD</th>
                    <th className="w-20 px-2 py-1.5 text-right">TMU</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row, index) => (
                    <tr key={`${row.seq_no ?? index}-${index}`} className="border-t align-top">
                      <td className="px-2 py-1.5 text-slate-400">{row.seq_no ?? index + 1}</td>
                      <td className="px-2 py-1.5 text-slate-700">{row.sub_activity || '—'}</td>
                      <td className="px-2 py-1.5 text-slate-500">{row.method || '—'}</td>
                      <td className="px-2 py-1.5 text-right font-medium text-emerald-700">
                        {row.tmu ?? '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
      {lbResult && (
        <pre className="mt-2 font-mono text-xs bg-slate-50 p-2 rounded max-h-72 overflow-auto">{lbResult}</pre>
      )}
    </div>
  )
}
