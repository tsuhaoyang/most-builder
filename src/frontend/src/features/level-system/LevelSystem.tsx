// ADR-046：工序關係頁（Level System 的後繼）。外殼只做 worksheet 載入守衛；內容在 PrecedencePage.tsx。
// 舊的排編輯（作業順序、進階檢視）已移除；匯出、產線視角、LB 回寫、通知保留並接在新畫面上。
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useWiStore } from '../wi-workbench/store'
import { useWorkspace } from '../../shared/workspace'
import { WorksheetRequiredNotice } from '../../shared/ui/WorksheetRequiredNotice'
import { useWorksheetWorkspace } from '../wi-workbench/useWorksheetWorkspace'
import { useMe, canEdit } from '../../shared/auth/useMe'
import { useLevelStore } from './store'
import { PrecedencePage } from './PrecedencePage'

export function LevelSystem() {
  const { t } = useTranslation()
  const activeWs = useWorkspace(s => s.activeWs)
  const worksheet = useWorksheetWorkspace(activeWs)
  const rows = useWiStore(s => s.rows)
  const sync = useLevelStore(s => s.sync)
  const { data: me } = useMe()

  // 進場/列變動即同步 levelMap（動作設定存在 levelMap）
  useEffect(() => { sync() }, [rows]) // eslint-disable-line react-hooks/exhaustive-deps

  // ADR-021 Phase 3：worksheet 情境只能從分析案件進入
  if (!activeWs) return <WorksheetRequiredNotice />

  if (worksheet.isLoading)
    return <div className="bg-white rounded-xl border p-6 text-slate-500">{t('levelSystem.loadingWorksheet')}</div>

  if (worksheet.error)
    return <div className="bg-white rounded-xl border p-6 text-red-600">{t('levelSystem.worksheetLoadFailed', { message: (worksheet.error as Error).message })}</div>

  if (!rows.length)
    return <div className="bg-white rounded-xl border p-6 text-slate-500">{t('levelSystem.noRows')}</div>

  // 只有草稿版本能改（凍結版本後端回 409）；沒有編輯權限的角色也只能看
  const editable = canEdit(me) && worksheet.data?.status === 'draft'
  return (
    <div className="bg-white rounded-xl border p-4">
      <PrecedencePage activeWs={activeWs} editable={editable} />
    </div>
  )
}
