// 案件情境列（ADR-021 Phase 3）：wi tab（工時表編輯器）頂部常駐。
// 資料來源：workspace store 的 activeCaseMeta（由 CasesPage / NewCaseModal 進入時寫入）。
// 返回動線：dispatch ddm:switch-tab → 'case'（App.tsx 監聽切 tab）。
// ADR-039 U1：Level 移出側欄，暫時在這裡切「工時表／工序關係」；U3／U4 改成工時表頁的步驟分頁。
import { useTranslation } from 'react-i18next'
import { useWorkspace } from '../../shared/workspace'
import { useWiStore } from '../wi-workbench/store'
import { StatusBadge } from './status'

export function CaseContextBar({ current }: { current: 'wi' | 'level' }) {
  const { t } = useTranslation()
  const meta = useWorkspace((s) => s.activeCaseMeta)

  const go = (tab: string) => {
    // 切頁會卸載編輯器，重新進來時會重讀工時表：有未存檔修改就先確認
    if (tab !== current && useWiStore.getState().hasUnsaved() && !window.confirm(t('cases.contextBar.unsavedConfirm'))) return
    window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: tab }))
  }
  const goBack = () => go('case')
  const step = (tab: 'wi' | 'level', label: string) => (
    <button type="button" onClick={() => go(tab)} aria-pressed={current === tab} data-testid={`context-step-${tab}`}
      className={`px-2 py-1 rounded text-xs ${current === tab ? 'bg-sky-600 text-white' : 'border text-slate-600 hover:bg-slate-50'}`}>
      {label}
    </button>
  )

  return (
    <div
      data-testid="case-context-bar"
      className="bg-white rounded-xl border px-4 py-2 mb-3 flex flex-wrap items-center gap-3 text-sm"
    >
      <button
        onClick={goBack}
        className="px-2 py-1 border rounded text-slate-600 hover:bg-slate-50 transition-colors"
      >
        {t('cases.contextBar.back')}
      </button>
      {meta ? (
        <>
          <span className="font-medium text-slate-800">{meta.processName}</span>
          <span className="text-xs text-slate-500">
            {t('cases.contextBar.meta', {
              product: meta.productName,
              sku: meta.skuName,
              version: meta.versionNo,
            })}
          </span>
          <StatusBadge status={meta.status} />
        </>
      ) : (
        <span className="text-xs text-slate-400">{t('cases.contextBar.editingContext')}</span>
      )}
      <span className="ml-auto flex gap-1">
        {step('wi', t('cases.contextBar.worksheet'))}
        {step('level', t('cases.contextBar.level'))}
      </span>
    </div>
  )
}
