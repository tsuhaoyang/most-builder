/**
 * 第三輪盲測的 UX 修正（單句分頁不顯示手動編輯器、核准按鈕擋下並列原因、已核准工時表頁頂的「另存新版」、
 * 唯讀身分的按鈕、SKU 代碼重複與最後一位管理者的訊息、登入頁員編空白的說明）。
 * 全部 /api/** 由 page.route 攔截，不寫共用 DB。
 */
import { test, expect, type Page, type Route } from '@playwright/test'

test.setTimeout(60_000)

const WS = 'ws-uat3'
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

interface Opts {
  level?: number
  status?: 'draft' | 'approved' | 'retired'
  rows?: unknown[]
  openDrafts?: number
  approveError?: { code: string; message: string }
}

function mockApi(page: Page, o: Opts = {}) {
  const level = o.level ?? 3
  const status = o.status ?? 'draft'
  const rows = o.rows ?? [ROW]
  const calls = { clone: [] as Array<Record<string, unknown>>, approve: 0 }
  const json = (route: Route, body: unknown, st = 200) =>
    route.fulfill({ status: st, contentType: 'application/json', body: JSON.stringify(body) })
  const drafts = Array.from({ length: o.openDrafts ?? 0 }, (_, i) => ({
    id: `d${i}`, worksheet_id: WS, group_key: `g${i}`, order_in_group: 0, sort_order: i, source: 'manual', status: 'pending',
    content: { narrative: '草稿' }, ai_candidates: null, ai_parse_run_id: null, import_row_id: null, source_revision: 1,
    created_by: 'x', created_at: '2026-01-01T00:00:00Z', updated_by: null, updated_at: '2026-01-01T00:00:00Z',
    confirmed_by: null, confirmed_at: null, committed_by: null, committed_at: null, committed_wi_row_id: null,
    source_rule_set_id: null, parse_snapshot: null, stale_reason: null,
  }))
  const item = {
    process_version_id: 'pv', worksheet_id: WS, version_no: 'v4', status, site_id: 's', site_name: 'Site', product_id: 'p1',
    product_name: 'Product X', sku_id: 'sk1', sku_name: 'SKU 001', process_name: 'UAT3 工時表', total_tmu: 10,
    created_at: '2026-01-01T00:00:00Z', approved_at: null, model_label: null, version_count: 1,
    versions: [{ process_version_id: 'pv', worksheet_id: WS, version_no: 'v4', status, total_tmu: 10, created_at: '2026-01-01T00:00:00Z', approved_at: null }],
  }
  return page.route('/api/**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const method = req.method()
    if (path === '/api/v2/me') return json(route, { employee_no: 'U1', roles: [], level, locale: 'zh-TW' })
    if (path === '/api/v2/cases') return json(route, { total: 1, items: [item] })
    if (path === `/api/v2/worksheets/${WS}/approve` || path === `/api/v2/worksheets/${WS}/publish`) {
      calls.approve += 1
      return json(route, { error: { code: o.approveError?.code, message: o.approveError?.message, detail: { code: o.approveError?.code } } }, 409)
    }
    if (path === `/api/v2/worksheets/${WS}/clone` && method === 'POST') {
      calls.clone.push(JSON.parse(req.postData() ?? '{}'))
      return json(route, { new_worksheet_id: 'ws-new', version_no: 'v5', status: 'draft', source_version_no: 'v4', revision_no: 1, layout_mode: 'carry' })
    }
    if (path === `/api/v2/worksheets/${WS}/layout`) {
      return json(route, { worksheet_id: WS, sku_id: 'sk1', latest_version_id: 'lv1', is_latest: true,
        layout: { zones: [], version: { id: 'lv1', sku_id: 'sk1', process_version_id: 'pv', version_no: 1, base_version_id: null,
          operator: null, zone_count: 0, scene_bytes: 0, created_by: 'x', created_at: '2026-01-01T00:00:00Z' } } })
    }
    if (path === `/api/v2/worksheets/${WS}/layouts`) return json(route, { sku_id: 'sk1', pinned_version_id: 'lv1', latest_version_id: 'lv1', versions: [] })
    if (path === `/api/v2/worksheets/${WS}/versions`) {
      return json(route, { status, model_label: null, process_version_id: 'pv',
        versions: [{ worksheet_id: WS, version_no: 'v4', status, model_label: null, is_current: true }] })
    }
    if (path === `/api/v2/worksheets/${WS}/drafts`) return json(route, { worksheet_id: WS, items: drafts })
    if (path === `/api/v2/worksheets/${WS}/work-rows`) {
      return json(route, { worksheet_id: WS, revision_no: 1, layout_version_id: null, items: [],
        summary: { total: 0, written: 0, unconfirmed: 0, pending: 0, blocked_rows: 0, review_rows: 0, by_code: {} } })
    }
    if (path === `/api/v2/worksheets/${WS}`) {
      return json(route, { worksheet_id: WS, status, total_tmu: 10, rows, default_rule_set: null, revision_no: 1, content_hash: null, distance_check_required: false })
    }
    if (path === '/api/v2/minimost/calculate') return json(route, { seq: 'GM', total_tmu: 10, total_seconds: 0.36, tech_line: 'A1 B0 G1' })
    if (path === '/api/v2/rule-sets/active') return json(route, { id: 'rs-1', code: 'MINIMOST_FACTORY_V2', name_zh: 'v2' })
    if (path.startsWith('/api/v2/rule-sets/') && path.endsWith('/options')) return json(route, OPTS)
    if (path === '/api/v2/wi-ai/status') return json(route, { enabled: false, available: false })
    if (path === '/api/v2/products') return json(route, [{ id: 'p1', site_id: 's', name_zh: 'Product X', is_active: true }])
    if (path === '/api/v2/skus' && method === 'GET') return json(route, [{ id: 'sk1', product_id: 'p1', sku_code: 'EXIST', name_zh: null }])
    if (path === '/api/v2/skus' && method === 'POST') {
      return json(route, { error: { code: 'CONFLICT', message: '此產品下 sku_code 已存在：EXIST', detail: { code: 'CONFLICT', resource: 'sku', field: 'sku_code' } } }, 409)
    }
    if (path === '/api/v2/audit-log') return json(route, { total: 0, items: [] })
    if (method === 'GET') return json(route, [])
    return json(route, { detail: `unexpected ${method} ${path}` }, 500)
  }).then(() => calls)
}

async function openWorksheetPage(page: Page, step: number) {
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('UAT3 工時表').first().click()
  await page.getByTestId('detail-edit').click()
  await page.getByTestId(`ws-step-${step}`).click()
}

test('單句／整份上傳分頁不顯示手動編輯器；手動分頁才顯示', async ({ page }) => {
  await mockApi(page)
  await openWorksheetPage(page, 2)
  await expect(page.getByTestId('manual-editor')).toBeVisible()
  await expect(page.getByTestId('editor-add')).toBeVisible()
  await page.getByTestId('input-mode-sentence').click()
  await expect(page.getByTestId('sentence-input')).toBeVisible()
  await expect(page.getByTestId('manual-editor')).toBeHidden()
  await expect(page.getByTestId('editor-add')).toBeHidden()
  await page.getByTestId('input-mode-upload').click()
  await expect(page.getByTestId('upload-entry')).toBeVisible()
  await expect(page.getByTestId('manual-editor')).toBeHidden()
  await page.getByTestId('input-mode-manual').click()
  await expect(page.getByTestId('manual-editor')).toBeVisible()
})

test('核准：工時表沒有動作時按鈕停用並列原因；編輯區有未寫入的列也擋', async ({ page }) => {
  await mockApi(page, { rows: [] })
  await openWorksheetPage(page, 6)
  await expect(page.getByTestId('step4-approve')).toBeDisabled()
  await expect(page.getByTestId('approve-blocker-empty')).toContainText('工時表還沒有任何動作，請先到步驟 2 輸入')
})

test('核准：編輯區還有 N 列沒寫入 → 只顯示提示，不停用核准（後端不擋）', async ({ page }) => {
  await mockApi(page, { openDrafts: 2 })
  await openWorksheetPage(page, 6)
  await expect(page.getByTestId('approve-drafts-note')).toContainText('編輯區還有 2 列沒寫入工時表')
  await expect(page.getByTestId('approve-blocker-drafts')).toHaveCount(0)
  await expect(page.getByTestId('step4-approve')).toBeEnabled()
})

test('核准：後端回「工序關係還沒整理好」顯示白話訊息，不再提 Level System 驗證', async ({ page }) => {
  await mockApi(page, { approveError: { code: 'LEVEL_VALIDATION_REQUIRED', message: '發布前需先通過 Level 驗證' } })
  await openWorksheetPage(page, 6)
  await expect(page.getByTestId('approve-blockers')).toBeHidden()
  await page.getByTestId('step4-approve').click()
  const err = page.getByTestId('approve-error')
  await expect(err).toContainText('工序關係還沒整理好')
  await expect(err).not.toContainText('Level System')
})

test('已核准的工時表：頁頂有「另存新版」，寫入鈕停用並說明；另存會呼叫 clone', async ({ page }) => {
  const calls = await mockApi(page, { status: 'approved' })
  await openWorksheetPage(page, 1)
  await expect(page.getByTestId('ws-version-label')).toContainText('版本 v4（修訂 1）')
  await expect(page.getByTestId('layout-open-edit')).toBeDisabled()
  await expect(page.getByTestId('layout-locked-note')).toContainText('這份工時表已核准，只能看。要修改請另存新版')
  await page.getByTestId('ws-step-2').click()
  await expect(page.getByTestId('editor-add')).toBeDisabled()
  await expect(page.getByTestId('ws-locked-note')).toContainText('這份工時表已核准，只能看。要修改請另存新版')

  await page.getByTestId('ws-save-as').click()
  const dlg = page.getByTestId('save-as-modal')
  await expect(dlg.getByTestId('save-as-layout-carry')).toBeChecked()
  await dlg.getByTestId('save-as-layout-fresh').check()
  await dlg.getByTestId('save-as-go').click()
  await expect(dlg).toBeHidden()
  expect(calls.clone).toEqual([{ layout_mode: 'fresh' }])
  await expect(page.getByTestId('ws-version-label')).toContainText('版本 v5')
  // 另存後明確回到新版的步驟 1（原本停在步驟 2）
  await expect(page.getByTestId('ws-step-1')).toHaveAttribute('aria-selected', 'true')
})

test('草稿狀態的工時表頁頂沒有「另存新版」', async ({ page }) => {
  await mockApi(page)
  await openWorksheetPage(page, 1)
  await expect(page.getByTestId('ws-save-as')).toHaveCount(0)
})

test('唯讀身分：新增與編輯入口停用並說明，「檢視」保留；已核准頁的另存新版也停用', async ({ page }) => {
  await mockApi(page, { level: 0, status: 'approved' })
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await expect(page.getByTestId('case-new')).toBeDisabled()
  await expect(page.getByTestId('case-new')).toHaveAttribute('title', '您是唯讀身分，不能修改')
  await page.getByText('UAT3 工時表').first().click()
  await expect(page.getByTestId('detail-edit')).toBeDisabled()
  await expect(page.getByTestId('detail-edit')).toHaveAttribute('title', '您是唯讀身分，不能修改')
  await page.getByTestId('detail-view').click()
  await expect(page.getByTestId('ws-save-as')).toBeDisabled()
  await expect(page.getByTestId('ws-save-as')).toHaveAttribute('title', '您是唯讀身分，不能修改')
})

test('新增 SKU 代碼重複：顯示白話訊息', async ({ page }) => {
  await mockApi(page)
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByTestId('case-new').click()
  const dlg = page.getByRole('dialog')
  await dlg.getByTestId('new-ws-product').selectOption('p1')
  await dlg.getByTestId('new-ws-sku').selectOption({ label: '＋ 新增 SKU…' })
  await dlg.getByTestId('new-sku-code').fill('EXIST')
  await dlg.getByTestId('new-sku-submit').click()
  await expect(dlg.getByTestId('new-ws-error')).toHaveText('這個 SKU 代碼已經存在，請改用別的代碼')
})

test('最後一位管理者：訊息是白話，沒有 409 前綴', async ({ page }) => {
  await mockApi(page)
  await page.route('**/api/v2/admin/users**', async r => {
    if (r.request().method() === 'PATCH') {
      return r.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({
        error: { code: 'CONFLICT', message: '不可移除最後一位啟用中的 admin', detail: { code: 'CONFLICT', reason: 'last_admin', resource: 'last_admin' } } }) })
    }
    return r.fulfill({ json: [
      { employee_no: 'U1', external_user_id: null, display_name: 'Me', roles: ['admin'], site_ids: [], is_active: true },
      { employee_no: 'U2', external_user_id: null, display_name: 'Other', roles: ['admin'], site_ids: [], is_active: true },
    ] })
  })
  await page.goto('/')
  await page.locator('nav').first().getByRole('button', { name: '使用者管理' }).click()
  await page.getByRole('row', { name: /U2/ }).getByRole('button', { name: '啟用' }).click()
  const msg = page.getByText('至少要保留一位啟用中的管理者，不能把最後一位降權或停用')
  await expect(msg).toBeVisible()
  await expect(msg).not.toContainText('409')
})

test('登入頁：員編空白時登入鈕停用並說明', async ({ page }) => {
  await page.route('**/api/v2/auth/me', r => r.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: '未登入' } } }))
  await page.goto('/')
  const btn = page.getByTestId('login-submit')
  await expect(btn).toBeDisabled()
  await expect(btn).toHaveAttribute('title', '請輸入員工編號')
  await expect(page.getByTestId('login-hint-empty')).toHaveText('請輸入員工編號')
  await page.getByTestId('login-page').getByLabel('員工編號').fill('E1')
  await expect(btn).toBeEnabled()
  await expect(page.getByTestId('login-hint-empty')).toHaveCount(0)
})

test('頁首「編輯區還有 N 列沒寫入」點了跳到步驟 4', async ({ page }) => {
  await mockApi(page, { openDrafts: 2 })
  await openWorksheetPage(page, 2)
  await page.getByTestId('ws-todo-drafts').click()
  await expect(page.getByTestId('ws-step-4')).toHaveAttribute('aria-selected', 'true')
})

test('新增工時表：只有草稿時說明要先核准才能另存新版', async ({ page }) => {
  await mockApi(page)
  await page.route('**/api/v2/skus/sk1/worksheets', r => r.fulfill({ json: [
    { worksheet_id: WS, version_no: 'v4', status: 'draft', analyst: null, model_label: null, has_layout: true, owner_employee_no: 'U1' }] }))
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByTestId('case-new').click()
  const dlg = page.getByRole('dialog')
  await dlg.getByTestId('new-ws-product').selectOption('p1')
  await dlg.getByTestId('new-ws-sku').selectOption('sk1')
  await expect(dlg.getByTestId('new-ws-continue')).toBeVisible()
  await expect(dlg.getByTestId('new-ws-draft-hint')).toHaveText('要另存新版，請先核准目前的草稿。')
})
