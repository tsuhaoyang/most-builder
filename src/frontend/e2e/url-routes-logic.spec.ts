/**
 * 網址路由的 path 解析／組合：純邏輯測試（不用 page；不需伺服器）。
 */
import { test, expect } from '@playwright/test'

import { buildPath, parseRoute } from '../src/features/layout/routes'

const ID = '11111111-2222-3333-4444-555555555555'

test('解析：首頁、清單、側邊頁面', () => {
  expect(parseRoute('/')).toEqual({ tab: 'dashboard', ws: '', step: 1 })
  expect(parseRoute('/cases').tab).toBe('case')
  expect(parseRoute('/master-data').tab).toBe('dictionaries')
  expect(parseRoute('/most-dictionary').tab).toBe('ruleset')
  expect(parseRoute('/users').tab).toBe('users')
  expect(parseRoute('/cases/').tab).toBe('case') // 結尾斜線容忍
})

test('解析：工時表與步驟 1–6；省略步驟＝步驟 1', () => {
  for (let s = 1; s <= 6; s++) expect(parseRoute(`/cases/${ID}/step/${s}`)).toEqual({ tab: 'wi', ws: ID, step: s })
  expect(parseRoute(`/cases/${ID}`)).toEqual({ tab: 'wi', ws: ID, step: 1 })
  expect(parseRoute(`/cases/${ID.toUpperCase()}/step/2`)).toEqual({ tab: 'wi', ws: ID.toUpperCase(), step: 2 })
})

test('無效路徑回首頁（步驟越界、非數字、怪字元、未知路徑、多餘段）', () => {
  const home = { tab: 'dashboard', ws: '', step: 1 }
  for (const p of [`/cases/${ID}/step/0`, `/cases/${ID}/step/7`, `/cases/${ID}/step/x`, `/cases/${ID}/step/1.5`,
    '/cases/a%20b/step/1', '/cases/ws-uat3/step/2', '/cases/abc/step/1', `/cases/${ID}x/step/1`, `/cases/${ID.slice(1)}/step/1`, '/cases/..%2F..%2Fetc/step/1', '/cases/%E0%A4%A/step/1', `/cases/${ID}/step/1/extra`, '/nope', '/api/v2/me', '']) {
    expect(parseRoute(p), p).toEqual(home)
  }
})

test('組合：每個 tab 的 path；wi 無工時表落在清單；未知 tab 回首頁', () => {
  expect(buildPath('dashboard', '', 1)).toBe('/')
  expect(buildPath('case', '', 1)).toBe('/cases')
  expect(buildPath('dictionaries', '', 1)).toBe('/master-data')
  expect(buildPath('ruleset', '', 1)).toBe('/most-dictionary')
  expect(buildPath('users', '', 1)).toBe('/users')
  expect(buildPath('wi', ID, 3)).toBe(`/cases/${ID}/step/3`)
  expect(buildPath('wi', '', 3)).toBe('/cases')
  expect(buildPath('zzz', '', 1)).toBe('/')
})

test('組合再解析來回一致', () => {
  for (const tab of ['dashboard', 'case', 'dictionaries', 'ruleset', 'users'] as const) {
    expect(parseRoute(buildPath(tab, '', 1)).tab).toBe(tab)
  }
  for (let s = 1; s <= 6; s++) expect(parseRoute(buildPath('wi', ID, s))).toEqual({ tab: 'wi', ws: ID, step: s })
})

test('setActiveWs：UUID 與空字串通過，非 UUID 忽略（縱深防禦）', async () => {
  const { useWorkspace } = await import('../src/shared/workspace')
  useWorkspace.getState().setActiveWs(ID)
  expect(useWorkspace.getState().activeWs).toBe(ID)
  useWorkspace.getState().setActiveWs('../../etc')
  useWorkspace.getState().setActiveWs('ws-uat3')
  expect(useWorkspace.getState().activeWs).toBe(ID)
  useWorkspace.getState().setActiveWs('')
  expect(useWorkspace.getState().activeWs).toBe('')
})
