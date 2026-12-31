/**
 * 網址路由（2026-12-29）：工時表與步驟反映在網址；深連結、重新整理、上一頁、側邊頁面、找不到。
 * 全部 /api/** 由 page.route 攔截，不寫共用 DB；需要 preview_server（後端對子路徑回 index.html）。
 */
import { test, expect, type Page, type Route } from '@playwright/test'

import { openSection } from './sections'

test.setTimeout(60_000)

const WS = '11111111-2222-3333-4444-555555555555'
const json = (route: Route, body: unknown, st = 200) =>
  route.fulfill({ status: st, contentType: 'application/json', body: JSON.stringify(body) })

const OPTS = {
  code: 'MINIMOST_FACTORY_V2', multiplier: 1,
  a_bands: { reach: [{ max_value: 5, index: 2 }], twist: [{ max_value: null, index: 0 }], foot: [{ max_value: null, index: 0 }] },
  b: [], g: [{ code: 'g_simple', label: '簡單抓握', modifier_key: null, requires_modifier: false }],
  p_bases: [{ code: 'p_put', label: '放置', label_en: 'Put' }], p_addons: [],
  m_verbs: [{ code: 'm_push', label: '推', pricing_kind: 'distance_ladder' }],
  x: [{ code: 'x_none', label: '無機器時間', mode: 'none' }], i: [{ code: 'i_none', label: '無', label_en: 'None' }],
}
const ROW = {
  wi_row_id: 'r1', seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null, object_vocab_id: null, from_vocab_id: null,
  to_vocab_id: null, tool_vocab_id: null, frequency: 1, simo_group_id: null, wi_group: null, distance_status: null,
  source_module_id: null, source_module_version: null,
  cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '拿起螺絲', narrative_en: null, slot_inputs: null, rule_set_id: 'rs-1', breakdown: [] },
  level: null, lb_tags: null,
}

async function mockApi(page: Page, o: { level?: number; rows?: unknown[] } = {}) {
  const item = {
    process_version_id: 'pv', worksheet_id: WS, version_no: 'v4', status: 'draft', site_id: 's', site_name: 'Site', product_id: 'p1',
    product_name: 'Product X', sku_id: 'sk1', sku_name: 'SKU 001', process_name: '網址工時表', total_tmu: 10,
    created_at: '2026-01-01T00:00:00Z', approved_at: null, model_label: null, version_count: 1,
    versions: [{ process_version_id: 'pv', worksheet_id: WS, version_no: 'v4', status: 'draft', total_tmu: 10, created_at: '2026-01-01T00:00:00Z', approved_at: null }],
  }
  await page.route('/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const method = route.request().method()
    if (path === '/api/v2/me') return json(route, { employee_no: 'U1', roles: [], level: o.level ?? 3, locale: 'zh-TW' })
    if (path === '/api/v2/cases') return json(route, { total: 1, items: [item] })
    if (path.startsWith('/api/v2/worksheets/99999999-0000-0000-0000-000000000000')) {
      return json(route, { error: { code: 'NOT_FOUND', message: 'not found', detail: { code: 'NOT_FOUND' } } }, 404)
    }
    if (path === `/api/v2/worksheets/${WS}`) {
      return json(route, { worksheet_id: WS, status: 'draft', total_tmu: 10, rows: o.rows ?? [], default_rule_set: null, revision_no: 1, content_hash: null, distance_check_required: false })
    }
    if (path === `/api/v2/worksheets/${WS}/work-rows`) {
      return json(route, { worksheet_id: WS, revision_no: 1, layout_version_id: null, items: [],
        summary: { total: 0, written: 0, unconfirmed: 0, pending: 0, blocked_rows: 0, review_rows: 0, by_code: {} } })
    }
    if (path === `/api/v2/worksheets/${WS}/drafts`) return json(route, { worksheet_id: WS, items: [] })
    if (path === '/api/v2/rule-sets/active') return json(route, { id: 'rs-1', code: 'MINIMOST_FACTORY_V2', name_zh: 'v2' })
    if (path.startsWith('/api/v2/rule-sets/') && path.endsWith('/options')) return json(route, OPTS)
    if (path === `/api/v2/worksheets/${WS}/layout`) {
      return json(route, { worksheet_id: WS, sku_id: 'sk1', latest_version_id: 'lv1', is_latest: true,
        layout: { zones: [], version: { id: 'lv1', sku_id: 'sk1', process_version_id: 'pv', version_no: 1, base_version_id: null,
          operator: null, zone_count: 0, scene_bytes: 0, created_by: 'x', created_at: '2026-01-01T00:00:00Z' } } })
    }
    if (path === `/api/v2/worksheets/${WS}/layouts`) return json(route, { sku_id: 'sk1', pinned_version_id: 'lv1', latest_version_id: 'lv1', versions: [] })
    if (path === '/api/v2/wi-ai/status') return json(route, { enabled: false, available: false })
    if (method === 'GET') return json(route, [])
    return json(route, { detail: `unexpected ${method} ${path}` }, 500)
  })
}

const path = (page: Page) => new URL(page.url()).pathname
const stepSelected = (page: Page, s: number) => expect(page.getByTestId(`ws-step-${s}`)).toHaveAttribute('aria-selected', 'true')

test('貼上 /cases/{id}/step/3 直接到該工時表的步驟 3；狀態列補回案件資訊；重新整理停留原處', async ({ page }) => {
  await mockApi(page)
  await page.goto(`/cases/${WS}/step/3`)
  await stepSelected(page, 3)
  await expect(page.getByTestId('case-context-bar')).toContainText('網址工時表')
  await page.reload()
  await stepSelected(page, 3)
  expect(path(page)).toBe(`/cases/${WS}/step/3`)
})

test('切步驟改變網址；上一頁回到前一步；點側邊導覽改變網址且上一頁回到工時表', async ({ page }) => {
  await mockApi(page)
  await page.goto(`/cases/${WS}/step/2`)
  await stepSelected(page, 2)
  await page.getByTestId('ws-step-5').click()
  await expect.poll(() => path(page)).toBe(`/cases/${WS}/step/5`)
  await page.goBack()
  await stepSelected(page, 2)
  expect(path(page)).toBe(`/cases/${WS}/step/2`)
  await page.goForward()
  await stepSelected(page, 5)

  await page.locator('nav').first().getByRole('button', { name: /使用者/ }).click()
  await expect.poll(() => path(page)).toBe('/users')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await expect.poll(() => path(page)).toBe('/cases')
  await page.goBack()
  await page.goBack()
  await stepSelected(page, 5)
  expect(path(page)).toBe(`/cases/${WS}/step/5`)
})

test('從清單打開工時表 → 網址帶 id 與步驟 1', async ({ page }) => {
  await mockApi(page)
  await page.goto('/cases')
  await page.getByText('網址工時表').first().click()
  await page.getByTestId('detail-edit').click()
  await expect.poll(() => path(page)).toBe(`/cases/${WS}/step/1`)
})

test('側邊頁面各有穩定網址，直接開啟與重新整理都停留', async ({ page }) => {
  await mockApi(page)
  await page.goto('/users')
  await expect(page.getByText(/使用者與角色/)).toBeVisible()
  await page.reload()
  await expect(page.getByText(/使用者與角色/)).toBeVisible()
  expect(path(page)).toBe('/users')
})

test('找不到或無權的工時表：顯示找不到、網址不被改寫、可回到清單', async ({ page }) => {
  await mockApi(page)
  await page.goto('/cases/99999999-0000-0000-0000-000000000000/step/4')
  await expect(page.getByTestId('ws-not-found')).toBeVisible()
  expect(path(page)).toBe('/cases/99999999-0000-0000-0000-000000000000/step/4')
  await page.getByRole('button', { name: '← 返回工時表清單' }).click()
  await expect.poll(() => path(page)).toBe('/cases')
})

test('無效網址回首頁並正規化成 /（不多一筆歷史）', async ({ page }) => {
  await mockApi(page)
  await page.goto(`/cases/${WS}/step/9`)
  await expect(page.getByText('MOST 字典總覽')).toBeVisible()
  expect(path(page)).toBe('/')
})

test('後端：/api 不存在的路徑回 404 JSON，不回 index.html', async ({ request }) => {
  const r = await request.get('/api/v2/definitely-not-here')
  expect(r.status()).toBe(404)
  expect(r.headers()['content-type']).toContain('application/json')
})

test('非 UUID 的工時表 id 當無效網址回首頁', async ({ page }) => {
  await mockApi(page)
  await page.goto('/cases/not-a-uuid/step/2')
  await expect(page.getByText('MOST 字典總覽')).toBeVisible()
  expect(path(page)).toBe('/')
})

test('角色守門：viewer 直接輸入 /users、/most-dictionary、/master-data 回首頁（admin 可進見上方 /users 測試）', async ({ page }) => {
  await mockApi(page, { level: 0 })
  for (const p of ['/users', '/most-dictionary', '/master-data']) {
    await page.goto(p)
    await expect(page.getByText('MOST 字典總覽')).toBeVisible()
    expect(path(page), p).toBe('/')
  }
})

test('角色守門：analyst 進得了 /master-data，進不了 /users；上一頁走到無權頁也回首頁', async ({ page }) => {
  await mockApi(page, { level: 1 })
  await page.goto('/master-data')
  await expect(page.getByText('MOST 字典總覽')).toHaveCount(0)
  expect(path(page)).toBe('/master-data')
  await page.goto('/users')
  await expect(page.getByText('MOST 字典總覽')).toBeVisible()
  expect(path(page)).toBe('/')
})

// ── 未存檔離開確認 ─────────────────────────────────────────────
// 清單 → 編輯工時表（/cases/{id}/step/1）→ 步驟 4 刪一列（未存檔）。歷史：/cases → step/1 → step/4。
async function openWithUnsaved(page: Page, dialogs: string[], answer: { accept: boolean } = { accept: false }) {
  await mockApi(page, { rows: [ROW] })
  await page.goto('/cases')
  await page.getByText('網址工時表').first().click()
  await page.getByTestId('detail-edit').click()
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'table')
  await expect(page.getByRole('cell', { name: '拿起螺絲' })).toBeVisible()
  // 單一 dialog 處理器：刪列本身的確認一律接受；其餘（離開確認）記錄後依 answer 回應
  page.on('dialog', d => {
    if (!d.message().includes('未存檔的修改')) { void d.accept(); return }
    dialogs.push(d.message())
    void (answer.accept ? d.accept() : d.dismiss())
  })
  await page.getByRole('row').filter({ hasText: '拿起螺絲' }).getByRole('button').last().click()
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
}

test('未存檔：上一頁離開工時表 → 確認取消 → 網址與畫面不變', async ({ page }) => {
  const dialogs: string[] = []
  await openWithUnsaved(page, dialogs)
  await page.goBack() // step/4 → step/1：同一份工時表，不問
  await stepSelected(page, 1)
  expect(dialogs).toHaveLength(0)
  await page.goBack() // → /cases：離開工時表，要問；dialog 事件處理器取消
  await expect.poll(() => dialogs.length).toBe(1)
  await expect.poll(() => path(page)).toBe(`/cases/${WS}/step/1`)
  await stepSelected(page, 1)
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
})

test('未存檔：上一頁離開工時表 → 確認接受 → 離開到清單', async ({ page }) => {
  const dialogs: string[] = []
  await openWithUnsaved(page, dialogs, { accept: true })
  await page.goBack()
  await page.goBack()
  await expect.poll(() => dialogs.length).toBe(1) // 網址在 popstate 時就已是 /cases，要先等確認框被回應
  await expect.poll(() => path(page)).toBe('/cases')
  await expect(page.getByText('網址工時表').first()).toBeVisible()
})

test('未存檔：同一份工時表內切步驟不問；beforeunload 依是否有未存檔決定要不要擋', async ({ page }) => {
  const dialogs: string[] = []
  await openWithUnsaved(page, dialogs)
  await page.getByTestId('ws-step-2').click()
  await page.getByTestId('ws-step-5').click()
  await page.getByTestId('ws-step-4').click()
  await stepSelected(page, 4)
  expect(dialogs).toHaveLength(0)
  const prevented = () => page.evaluate(() => {
    const e = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(e)
    return e.defaultPrevented
  })
  expect(await prevented()).toBe(true)
})

test('沒有未存檔修改時 beforeunload 不擋', async ({ page }) => {
  await mockApi(page, { rows: [ROW] })
  await page.goto(`/cases/${WS}/step/4`)
  await stepSelected(page, 4)
  const prevented = await page.evaluate(() => {
    const e = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(e)
    return e.defaultPrevented
  })
  expect(prevented).toBe(false)
})
