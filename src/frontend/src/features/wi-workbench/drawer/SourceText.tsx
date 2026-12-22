// 抽屜最上方的原話（唯讀）：上傳或輸入的那一句，以及上傳檔的列號。人工新增的列沒有原話，不顯示。
import { useTranslation } from 'react-i18next'

export function SourceText({ text, rowNo }: { text?: string | null; rowNo?: number | null }) {
  const { t } = useTranslation()
  if (!text) return null
  return (
    <div className="rounded border bg-slate-50 px-2 py-1.5" data-testid="drawer-source">
      <div className="text-xs text-slate-500">
        {t('workbench.drawer.sourceLabel')}
        {rowNo != null && <span className="ml-2" data-testid="drawer-source-rowno">{t('workbench.workRows.group.rowNo', { n: rowNo })}</span>}
      </div>
      <div className="text-sm whitespace-pre-wrap break-words" data-testid="drawer-source-text">{text}</div>
    </div>
  )
}
