// 匯出：LB CSV 下載、報告（工作項數與 group 數）、錯誤與警告清單。從舊的進階檢視（AdvancedView）抽出，
// ADR-046 起排編輯畫面移除，只留匯出。
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useWiStore } from '../wi-workbench/store'
import { useRowNarr } from '../wi-workbench/useRowNarr'
import { useLbReport, type LbReportDiag } from './api'

// 匯出阻擋錯誤碼（ADR-035 Spec §8.1）——每碼一個 fix-hint i18n key：levelSystem.exportErr.<CODE>
const EXPORT_ERR_CODES = [
  'E_NARRATIVE_EN_MISSING', 'E_LEVEL_DISCRETE_UNSUPPORTED', 'E_GENERAL_ROLE_MISSING',
  'E_GENERAL_ROLE_ACTION_MISMATCH', 'E_SEGMENT_CROSS_GROUP', 'E_OFFLINE_INCONSISTENT',
  'E_ATOMIC_QUANTITY', 'E_ATOMIC_CROSS_GROUP',
  'E_TASK_GRAPH_INVALID', 'E_MACHINE_QUANTITY', 'E_MACHINE_IN_ATOMIC', 'E_OFFLINE_PINNED',
  'E_GROUP_ID_RESERVED', 'E_TMU_CONSERVATION', 'E_GENERAL_QUANTITY', 'E_GENERAL_MACHINE',
  'E_GROUP_PINNED_CONFLICT',
] as const

export function ExportPanel({ worksheetId, saved, onGoto }: { worksheetId: string; saved: boolean; onGoto?: (wiRowId: string) => void }) {
  const { t } = useTranslation()
  const rows = useWiStore(s => s.rows)
  const rowNarr = useRowNarr()
  // wi_row_id → 「#序號 動作名稱」（不給使用者看 UUID）
  const nameOf = (id: string): string => {
    const i = rows.findIndex(r => r.id === id)
    if (i < 0) return `#? (${id.slice(0, 8)})`  // 找不到列（已刪除或還沒載入）：不留空白，至少給個可對照的代號
    const text = rowNarr(rows[i]) || ''
    return `#${i + 1}${text ? ' ' + (text.length > 24 ? text.slice(0, 23) + '…' : text) : ''}`
  }
  const goLink = (id: string | null | undefined) => id && rows.some(r => r.id === id) && onGoto ? (
    <button type="button" data-testid="export-goto" className="ml-1 underline text-sky-700" onClick={() => onGoto(id)}>{t('levelSystem.jobs.notices.goto')}</button>
  ) : null
  const [preview, setPreview] = useState(true)
  const report = useLbReport(worksheetId, preview && saved)
  const data = report.data
  const errors = data?.errors ?? []
  const warnings = data?.warnings ?? []
  const blockExport = errors.length > 0
  const groupCount = data ? Object.keys(data.groups).length : 0

  const hintKey = (code: string) =>
    (EXPORT_ERR_CODES as readonly string[]).includes(code) ? `levelSystem.exportErr.${code}` : ''

  const doExport = () => { window.location.href = `/api/v2/worksheets/${worksheetId}/export/lb-csv` }

  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-2 space-y-2">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs font-semibold text-slate-700">{t('levelSystem.export.title')}</span>
        <button data-testid="preview-button" className="px-2 py-1 border rounded text-xs bg-white disabled:opacity-40"
          disabled={!saved || report.isFetching} onClick={() => setPreview(true)}>
          {report.isFetching ? t('levelSystem.export.previewing') : t('levelSystem.export.preview')}
        </button>
        {!saved && <span className="text-[11px] text-amber-700">{t('levelSystem.export.saveToPreview')}</span>}
        <button data-testid="export-button" className="px-2 py-1 border rounded text-xs bg-emerald-50 disabled:opacity-40"
          disabled={!saved || !data || blockExport} onClick={doExport}>
          {t('levelSystem.export.download')}
        </button>
      </div>

      {report.error && <div className="text-[11px] text-red-600">{t('levelSystem.export.reportFailed', { message: (report.error as Error).message })}</div>}

      {data && <div className="text-[11px] text-slate-500">
        {t('levelSystem.export.summary', { tasks: data.tasks_out, groups: groupCount, version: data.contract_version })}
      </div>}

      {blockExport &&
        <ul data-testid="export-error-list" className="text-[11px] text-red-700 space-y-0.5">
          {errors.map((e: LbReportDiag, k: number) =>
            <li key={k}>✗ <span className="font-mono">{e.code}</span>{e.wi_row_id && nameOf(e.wi_row_id) ? ` (${nameOf(e.wi_row_id)})` : ''} — {hintKey(e.code) ? t(hintKey(e.code)) : e.message}{goLink(e.wi_row_id)}</li>)}
        </ul>}

      {!blockExport && warnings.length > 0 &&
        <ul className="text-[11px] text-amber-700 space-y-0.5">
          {warnings.map((w: LbReportDiag, k: number) =>
            <li key={k}>⚠ <span className="font-mono">{w.code}</span>{w.wi_row_id && nameOf(w.wi_row_id) ? ` (${nameOf(w.wi_row_id)})` : ''} — {w.message}{goLink(w.wi_row_id)}</li>)}
        </ul>}
    </div>
  )
}
