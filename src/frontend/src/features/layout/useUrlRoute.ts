// 網址 ⇄ 畫面狀態雙向同步（2026-12-29 網址路由）。不引入路由套件：
//   狀態 → 網址：tab／activeWs／worksheetStep 任一改變，網址不同就 pushState（步驟也 push，上一頁回前一步）。
//     首次載入遇到無效網址用 replaceState 正規化，不多塞一筆歷史。
//   網址 → 狀態：popstate 時解析 path 還原 tab／工時表／步驟。
//     離開有未存檔修改的工時表（換工時表或離開工時表頁）沿用既有的離開確認；取消就把網址推回原處。
// 工時表讀取 404 時網址保持原樣，由 WorksheetPage 顯示「找不到」（不改寫成 /）。
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspace } from '../../shared/workspace'
import { useWiStore } from '../wi-workbench/store'
import { buildPath, parseRoute } from './routes'

export function initialRoute() {
  const r = parseRoute(window.location.pathname)
  // 深連結：在第一次 render 前把工時表與步驟放進 store（WorksheetPage 掛上時就讀得到）
  if (r.tab === 'wi') useWorkspace.setState({ activeWs: r.ws, worksheetStep: r.step })
  return r
}

export function useUrlRoute(tab: string, setTab: (t: string) => void, allowed: (tab: string) => boolean = () => true) {
  const { t } = useTranslation()
  const ws = useWorkspace((s) => s.activeWs)
  const step = useWorkspace((s) => s.worksheetStep)
  const tabRef = useRef(tab)
  tabRef.current = tab
  const lastPath = useRef(window.location.pathname)
  const synced = useRef(false)
  const allowedRef = useRef(allowed)
  allowedRef.current = allowed

  useEffect(() => {
    const want = buildPath(tab, ws, step)
    if (want !== window.location.pathname) {
      window.history[synced.current ? 'pushState' : 'replaceState'](null, '', want)
    }
    synced.current = true
    lastPath.current = want
  }, [tab, ws, step])

  useEffect(() => {
    const onPop = () => {
      let r = parseRoute(window.location.pathname)
      // 角色守門：上一頁／下一頁走到無權的側邊頁 → 當首頁（網址一併正規化）
      if (!allowedRef.current(r.tab)) { r = parseRoute('/'); window.history.replaceState(null, '', '/') }
      const cur = useWorkspace.getState()
      const leaving = tabRef.current === 'wi' && (r.tab !== 'wi' || r.ws !== cur.activeWs)
      if (leaving && useWiStore.getState().hasUnsaved() && !window.confirm(t('cases.page.unsavedConfirm'))) {
        window.history.pushState(null, '', lastPath.current)
        return
      }
      if (r.tab === 'wi') {
        useWorkspace.setState(r.ws === cur.activeWs
          ? { worksheetStep: r.step }
          : { activeWs: r.ws, worksheetStep: r.step, activeCaseMeta: null, focusRowIds: [] })
      }
      setTab(r.tab)
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [setTab, t])
}
