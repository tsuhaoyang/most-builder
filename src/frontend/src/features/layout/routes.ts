// 網址路由（2026-12-29）：path ⇄ 畫面狀態的純函式，沒有 DOM／store 依賴，可在 node 直接測。
//   /                              首頁（dashboard）
//   /cases                         工時表清單（case）
//   /cases/{worksheet_id}/step/{1..6}  工時表頁的指定步驟（wi；步驟 5＝工序關係、6＝審核發布）
//   /master-data                   主數據管理（dictionaries）
//   /most-dictionary               MOST 字典（ruleset）
//   /users                         使用者管理（users）
// 解析不到的路徑一律當首頁（呼叫端用 replaceState 正規化成 /）。
import { isWorksheetId, type WorksheetStep } from '../../shared/workspace'

export type RouteTab = 'dashboard' | 'case' | 'wi' | 'dictionaries' | 'ruleset' | 'users'

export interface Route {
  tab: RouteTab
  /** 只有 tab === 'wi' 有值 */
  ws: string
  step: WorksheetStep
}

const SIMPLE: Record<string, RouteTab> = {
  '/': 'dashboard',
  '/cases': 'case',
  '/master-data': 'dictionaries',
  '/most-dictionary': 'ruleset',
  '/users': 'users',
}
const PATH_OF: Partial<Record<string, string>> = Object.fromEntries(Object.entries(SIMPLE).map(([p, t]) => [t, p]))

const HOME: Route = { tab: 'dashboard', ws: '', step: 1 }

export function parseRoute(pathname: string): Route {
  const p = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
  const simple = SIMPLE[p]
  if (simple) return { tab: simple, ws: '', step: 1 }
  const m = /^\/cases\/([^/]+)(?:\/step\/(\d+))?$/.exec(p)
  if (m) {
    let id: string
    try { id = decodeURIComponent(m[1]) } catch { return HOME }
    if (!isWorksheetId(id)) return HOME
    const step = m[2] === undefined ? 1 : Number(m[2])
    if (!Number.isInteger(step) || step < 1 || step > 6) return HOME
    return { tab: 'wi', ws: id, step: step as WorksheetStep }
  }
  return HOME
}

/** 畫面狀態 → path。wi 沒有 worksheet 時落在清單；未知 tab 回首頁。 */
export function buildPath(tab: string, ws: string, step: number): string {
  if (tab === 'wi') return ws ? `/cases/${encodeURIComponent(ws)}/step/${step}` : '/cases'
  return PATH_OF[tab] ?? '/'
}
