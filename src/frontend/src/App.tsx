import { useState, useEffect, useRef, useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe, canEdit, isAdmin } from './shared/auth/useMe'
import { useLocaleSync } from './shared/i18n/useLocaleSync'
import { DictionaryPage } from './features/dictionary/DictionaryPage'
import { UsersPanel } from './features/users/UsersPanel'
import { AppLayout } from './features/layout/AppLayout'
import { DashboardPage } from './features/dashboard/DashboardPage'
import { CasesPage } from './features/cases/CasesPage'
import { DictionariesPage } from './features/dictionaries/DictionariesPage'
import { WorksheetPage } from './features/cases/WorksheetPage'
import { ErrorBoundary } from './shared/ui/ErrorBoundary'
import { WorksheetRequiredNotice } from './shared/ui/WorksheetRequiredNotice'
import { useWorkspace } from './shared/workspace'
import { confirmLeave } from './shared/leaveGuard'
import { initialRoute, useUrlRoute } from './features/layout/useUrlRoute'
import { useHydrateActiveCase } from './features/cases/useHydrateActiveCase'

export default function App() {
  const { t } = useTranslation()
  // 網址路由：首次載入依 path 決定畫面（深連結／重新整理停留原處）；之後 tab／工時表／步驟與網址雙向同步
  const [tab, setTab] = useState<string>(() => initialRoute().tab)
    useHydrateActiveCase(tab)
  const { data: me } = useMe()
  const activeWs = useWorkspace(s => s.activeWs)
  // 側邊頁角色守門（只管「網址進入」：深連結、重新整理、上一頁／下一頁；與 Sidebar 的 minRole 同規則）：
  // users／ruleset＝admin，dictionaries＝analyst。後端才是真正的權限邊界；程式內的 tab 切換
  // （ddm:switch-tab）不在這裡擋，頁內仍各自做唯讀處理（見 i18n-review 的第二層防線）。
  // /me 未到之前不渲染受限頁；到了才判斷，無權就用 replaceState 回首頁（不留歷史）。
  const tabAllowed = (id: string): boolean => (id === 'users' || id === 'ruleset' ? isAdmin(me) : id === 'dictionaries' ? canEdit(me) : true)
  const entryGuard = useRef(true)
  useEffect(() => {
    if (!me || !entryGuard.current) return
    entryGuard.current = false
    if (!tabAllowed(tab)) { window.history.replaceState(null, '', '/'); setTab('dashboard') }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me])
  const allowedRef = useRef(tabAllowed)
  allowedRef.current = tabAllowed
  useUrlRoute(tab, setTab, (id) => allowedRef.current(id))
  // 離開工時表頁的共同出口（側欄、返回清單、程式內切換）：有沒存檔或沒套用的修改就先問
  const tabRef = useRef(tab)
  tabRef.current = tab
  const goTab = useCallback((next: string) => {
    if (tabRef.current === 'wi' && next !== 'wi' && !confirmLeave()) return
    setTab(next)
  }, [])
  useLocaleSync(me) // ADR-032 D3.2：/me 到達後伺服器 locale 成為權威值

  // Allow CasesPage (and future features) to request a tab switch via custom event
  useEffect(() => {
    const handler = (e: Event) => {
      const target = (e as CustomEvent<string>).detail
      // ADR-041：Level 是工時表頁的步驟 5「工序關係」，不是獨立 tab
      if (target === 'level') { useWorkspace.getState().setWorksheetStep(5); setTab('wi'); return }
      if (target) goTab(target)
    }
    window.addEventListener('ddm:switch-tab', handler)
    return () => window.removeEventListener('ddm:switch-tab', handler)
  }, [goTab])

  const renderContent = () => {
    if (entryGuard.current && !tabAllowed(tab)) return null // 網址進入的受限頁：/me 未到前不渲染；無權由上面的 effect 導回首頁
    switch (tab) {
      case 'dashboard':    return <DashboardPage />
      // MOST 工作台（workbench-v3）與 WI 專案（wi-project）依 ADR-038 D4 移除畫面（W6）；後端與資料保留
      // 'wi'＝工時表頁（ADR-039 D5：狀態列＋四個步驟），只從工時表清單或新增工時表進入
      case 'wi':
        return activeWs ? <WorksheetPage /> : <WorksheetRequiredNotice />
      case 'ruleset': return <DictionaryPage />
      case 'case':    return <CasesPage />
      case 'users':        return <UsersPanel />
      case 'dictionaries': return <DictionariesPage />
      default:
        return (
          <div className="bg-white rounded-xl border p-6 text-slate-500 text-sm">
            {t('app.tabInProgress', { tab })}
          </div>
        )
    }
  }

  return (
    <AppLayout
      activeTab={tab}
      onTabChange={goTab}
      me={me}
      // ADR-039 U4：標頭的「匯入 Excel」移除，整份上傳是工時表頁步驟 1 的一種輸入
    >
      {/* key={tab} remounts the boundary on tab switch → error state auto-clears.
          reset 目標與當前 tab 相同時 setTab 是 no-op → 改 full reload（review #4）。
          全域 WorksheetBar 已去全域化（ADR-021 Phase 3）：工時表情境只存在於工時表頁（ADR-039）。
          該元件已刪除（見 features/cases/NewCaseModal.tsx）；此處保留名字只為說明現況的由來。 */}
      <ErrorBoundary
        key={tab}
        onReset={() => {
          if (tab === 'dashboard') window.location.reload()
          else setTab('dashboard')
        }}
      >
        {renderContent()}
      </ErrorBoundary>
    </AppLayout>
  )
}
