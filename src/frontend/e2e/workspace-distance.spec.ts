/**
 * ADR-038 W8：區域與距離畫面（mock API）。
 *
 * 全部 /api/** 由 page.route 攔截，FakeDistance 在記憶體裡模擬：區域、DSX 物件與同步、物件歸區、距離建議、套用、
 * 整份存檔（只寫回帶了 distance_status 的列）與核准的距離檢查（DISTANCE_STATUS_MISSING）。
 *
 * 涵蓋（delivery plan〈W8〉）：
 * - 第 1、2、5 項：設區域 → 同步 → 歸區 → 算距離 → 勾選套用 → 標「此動作無距離」→ 存檔 → 核准通過
 * - 第 4、5 項：缺狀態時核准被擋，錯誤指出是哪一列
 * - 第 3、6、7、9 項：DSX 連不到、同步時站別不同、同一 DSX 物件綁多個區域、套用 409 列出每列原因
 * - 第 11 項：admin 看到並發布距離設定
 */
import { test, expect, type Page, type Route } from '@playwright/test'
import { openSection } from './sections'

test.setTimeout(60_000)

const WS = 'ws-w8'
const SKU = 'sk-w8'
const ADMIN_ME = { employee_no: 'IEC141289', roles: ['admin'], level: 3 }
const MOCK_CASES = {
  total: 1,
  items: [{
    process_version_id: 'pv-w8', worksheet_id: WS, version_no: 'v1', status: 'draft',
    site_id: 'st-1', site_name: 'Site A', product_id: 'p1', product_name: 'Product X',
    sku_id: SKU, sku_name: 'SKU 008', process_name: '距離測試', total_tmu: 20,
    created_at: '2026-01-01T00:00:00Z', approved_at: null, model_label: null, version_count: 1,
    versions: [{ process_version_id: 'pv-w8', worksheet_id: WS, version_no: 'v1',
      status: 'draft', total_tmu: 20, created_at: '2026-01-01T00:00:00Z', approved_at: null }],
  }],
}
const MOCK_OPTS = {
  code: 'MINIMOST_FACTORY_V2', multiplier: 1,
  a_bands: { reach: [{ max_value: 5, index: 2 }], twist: [{ max_value: null, index: 0 }], foot: [{ max_value: null, index: 0 }] },
  b: [], g: [{ code: 'g_simple', label: '簡單抓握', modifier_key: null, requires_modifier: false }],
  p_bases: [{ code: 'p_put', label: '放置', label_en: 'Put' }], p_addons: [],
  m_verbs: [], x: [{ code: 'x_none', label: '無機器時間', mode: 'none' }],
  i: [{ code: 'i_none', label: '無', label_en: 'None' }],
}
const CAT = { id: 'cat-pick', code: 'pick', name_zh: '拿料區', name_en: 'Pick', sort_order: 10, builtin: true }
const VOCAB = 'v-screw'
const NOW = '2026-11-24T10:00:00Z'

function row(id: string, seq: number, narrative: string, to: string | null = null) {
  return {
    wi_row_id: id, seq_no: seq, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: VOCAB, from_vocab_id: null, to_vocab_id: to, tool_vocab_id: null,
    frequency: 1, simo_group_id: null, wi_group: '上料', distance_status: null as string | null,
    source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative, narrative_en: null,
      slot_inputs: { seq: 'GM', rule_set_code: 'MINIMOST_FACTORY_V2', a0: { reach_cm: 5 }, g2: { g_code: 'g_simple' } },
      rule_set_id: 'rs-1', breakdown: [] },
    level: null, lb_tags: null,
  }
}

function suggestion(wiRowId: string, slot: string, status: string, extra: Record<string, unknown> = {}) {
  return {
    wi_row_id: wiRowId, slot, status, field: status === 'suggested' ? 'reach_cm' : null,
    distance_cm: status === 'suggested' ? 42 : null, reason: null,
    endpoints: { from: { source: 'person_offset' }, to: { source: 'zone_center' } },
    layout_version_id: 'lv-2', threshold_cm: 70, person_offset_cm: [0, 0, 140], modeling_policy_version_id: 'mp-1',
    computed_by: 'IEC141289', computed_at: NOW, ...extra,
  }
}

class FakeDistance {
  revision = 3
  status = 'draft'
  rows = [row('r1', 1, '拿起螺絲'), row('r2', 2, '放到治具', 'v-place')]  // r1 沒有「到哪裡」：不能標無距離（ADR-049 T4）
  // ADR-041 §3.5 修訂：SKU 的設置是不可變的版本；工時表釘住其中一版
  versions: Array<{ id: string; version_no: number; zones: Array<Record<string, unknown>>; base: string | null }> = []
  pinnedId: string | null = null
  sessions: Array<{ mode: string; layout_version_id: string | null }> = []
  captures: Array<Record<string, unknown>> = []
  closed: string[] = []
  repins: string[] = []
  assignments: Record<string, string | null> = {}
  suggestions: Array<Record<string, unknown>> = []
  // 使用者在 DSX 目前調整出來的區域（擷取時存成新版本）
  dsxZones: Array<{ code: string; name: string; center: { x: number; y: number; z: number } }> = [
    { code: 'Z-PICK-1', name: '螺絲盒區', center: { x: 30, y: 20, z: 90 } },
  ]
  dsxDown = false
  saves: Array<Record<string, unknown>> = []
  applies: Array<Record<string, unknown>> = []
  settingsPublished: Array<Record<string, unknown>> = []
  applyFail: { code: string; detail: Record<string, unknown> } | null = null
  publishes = 0
  checkRequired = true

  worksheet() {
    return { worksheet_id: WS, status: this.status, total_tmu: 20, rows: this.rows, default_rule_set: null,
      revision_no: this.revision, content_hash: null, distance_check_required: this.checkRequired }
  }
  /** 直接放一個已存在的版本（不經過 DSX）。 */
  addVersion(zones: Array<{ code: string; name: string; center: { x: number; y: number; z: number } }>) {
    const n = this.versions.length + 1
    this.versions.push({ id: `lv-${n}`, version_no: n, base: this.versions.at(-1)?.id ?? null,
      zones: zones.map(z => ({ id: `lv-${n}-${z.code}`, layout_version_id: `lv-${n}`, category_id: CAT.id, name: z.name,
        dsx_zone_code: z.code, center: z.center, dsx_objects: [] })) })
    if (this.pinnedId === null) this.pinnedId = this.versions.at(-1)!.id  // 直接放的版本＝工時表本來就釘著的
    return this.versions.at(-1)!
  }
  versionOut(v: FakeDistance['versions'][number]) {
    return { id: v.id, sku_id: SKU, version_no: v.version_no, base_version_id: v.base,
      operator: { code: 'OP-1', x: 0, y: 0, z: 95 }, zone_count: v.zones.length, scene_bytes: 10,
      created_by: 'IEC141289', created_at: NOW }
  }
  wsLayout() {
    const v = this.versions.find(x => x.id === this.pinnedId)
    const latest = this.versions.at(-1)
    return { worksheet_id: WS, sku_id: SKU, latest_version_id: latest?.id ?? null, is_latest: !latest || latest.id === v?.id,
      layout: v ? { version: this.versionOut(v), zones: v.zones } : null }
  }
}

function install(page: Page, fake: FakeDistance) {
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
  const err = (route: Route, status: number, code: string, detail: Record<string, unknown> = {}) =>
    json(route, { error: { code, message: code, detail: { code, ...detail } } }, status)

  void page.route('**/dsx-embed/**', route => route.fulfill({ contentType: 'text/html', body: '<html><body>dsx stub</body></html>' }))
  return page.route('/api/**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const method = req.method()
    const body = () => JSON.parse(req.postData() ?? '{}')

    // ADR-040 V3：步驟 1「物件歸區」子步驟的清單（只用來拿 sku_id、顯示區域設定）
    if (path === `/api/v2/worksheets/${WS}/drafts/objects`)
      return json(route, { worksheet_id: WS, sku_id: SKU, objects: [], drafts_without_object: 0 })
    if (path === `/api/v2/worksheets/${WS}/objects`)
      return json(route, { worksheet_id: WS, sku_id: SKU, layout_version_id: fake.pinnedId, objects: [
        { vocab_item_id: VOCAB, kind: 'part', name_zh: '螺絲', name_en: 'Screw', roles: ['object'], row_count: 2,
          zone_id: fake.assignments[VOCAB] ?? null },
      ] })
    if (path === '/api/v2/zone-categories') return json(route, [CAT])
    if (path === `/api/v2/worksheets/${WS}/layout`) return json(route, fake.wsLayout())
    if (path === `/api/v2/worksheets/${WS}/layouts`)
      return json(route, { sku_id: SKU, versions: [...fake.versions].reverse().map(v => fake.versionOut(v)) })
    if (path === `/api/v2/worksheets/${WS}/layout-sessions` && method === 'POST') {
      if (fake.dsxDown) return err(route, 502, 'DSX_UNREACHABLE')
      const b = body()
      fake.sessions.push({ mode: b.mode, layout_version_id: b.layout_version_id ?? null })
      return json(route, { session_id: `s${fake.sessions.length}`, embed_url: `/dsx-embed/s${fake.sessions.length}`,
        mode: b.mode, base_version_id: b.mode === 'edit' ? (fake.pinnedId ?? null) : b.layout_version_id })
    }
    if (path.startsWith(`/api/v2/worksheets/${WS}/layout-sessions/`) && method === 'DELETE') {
      fake.closed.push(path.split('/').at(-1)!)
      return route.fulfill({ status: 204 })
    }
    if (path === `/api/v2/worksheets/${WS}/layouts/capture` && method === 'POST') {
      const b = body()
      fake.captures.push(b)
      const latest = fake.versions.at(-1)
      const same = latest && JSON.stringify(latest.zones.map(z => [z.dsx_zone_code, z.center]))
        === JSON.stringify(fake.dsxZones.map(z => [z.code, z.center]))
      const v = same ? latest! : fake.addVersion(fake.dsxZones)
      fake.pinnedId = v.id  // ADR-047：擷取成功後後端自動釘到新版
      return json(route, { detail: { version: fake.versionOut(v), zones: v.zones }, unchanged: !!same,
        based_on_latest: true, carried_assignments: 0, dropped_assignments: 0 })
    }
    if (path === `/api/v2/worksheets/${WS}/layout-version` && method === 'POST') {
      const id = body().layout_version_id as string
      fake.repins.push(id)
      fake.pinnedId = id
      return json(route, { layout: fake.wsLayout(), unchanged: false, carried_assignments: 1, dropped_assignments: 0 })
    }
    if (path === `/api/v2/worksheets/${WS}/object-zones` && method === 'PUT') {
      for (const i of body().items as Array<{ vocab_item_id: string; zone_id: string | null }>) fake.assignments[i.vocab_item_id] = i.zone_id
      return json(route, { sku_id: SKU, layout_version_id: fake.pinnedId, items: [] })
    }
    if (path === `/api/v2/worksheets/${WS}/distance-suggestions` && method === 'GET')
      return json(route, { worksheet_id: WS, items: fake.suggestions })
    if (path === `/api/v2/worksheets/${WS}/distance-suggestions/compute` && method === 'POST') {
      fake.suggestions = [
        suggestion('r1', 'a0', 'suggested'), suggestion('r1', 'a6', 'suggested'),
        suggestion('r2', 'a0', 'suggested'), suggestion('r2', 'a6', 'needs_ie', { reason: 'a6_over_threshold', distance_cm: 95 }),
      ]
      return json(route, { worksheet_id: WS, items: fake.suggestions })
    }
    if (path === `/api/v2/worksheets/${WS}/distance-suggestions/apply` && method === 'POST') {
      const b = body()
      fake.applies.push(b)
      if (fake.applyFail) return err(route, 409, fake.applyFail.code, fake.applyFail.detail)
      if (b.base_revision !== fake.revision) return err(route, 409, 'WORKSHEET_REVISION_CONFLICT')
      for (const r of fake.rows) if ((b.wi_row_ids as string[]).includes(r.wi_row_id)) r.distance_status = 'confirmed'
      fake.revision += 1
      return json(route, { revision_no: fake.revision, rows: fake.rows })
    }
    if (path === '/api/v2/modeling-policy/distance-settings' && method === 'GET')
      return json(route, { modeling_policy_version_id: 'mp-1', version_no: 1, reach_foot_threshold_cm: 70,
        person_offset_cm: [0, 0, 95], body_height_cm: 170, bend_below_cm: 50, overhead_above_cm: 150, source: 'policy' })
    if (path === '/api/v2/modeling-policy/distance-settings' && method === 'POST') {
      fake.settingsPublished.push(body())
      return json(route, { modeling_policy_version_id: 'mp-2', version_no: 2, ...body(), source: 'policy' }, 201)
    }
    if (path === `/api/v2/worksheets/${WS}` && method === 'PUT') {
      // 後端行為：帶了 distance_status 的列以帶的為準；沒帶的保留
      const b = body()
      fake.saves.push(b)
      for (const r of b.rows as Array<{ id?: string; distance_status?: string | null }>) {
        const hit = fake.rows.find(x => x.wi_row_id === r.id)
        if (hit && 'distance_status' in r) hit.distance_status = r.distance_status ?? null
      }
      fake.revision += 1
      return json(route, fake.worksheet())
    }
    if (path === `/api/v2/worksheets/${WS}/versions`)
      return json(route, { worksheet_id: WS, version_no: 'v1', status: fake.status, sku_id: SKU, process_version_id: 'pv-w8',
        model_label: null, versions: [{ version_no: 'v1', status: fake.status, worksheet_id: WS, is_current: true,
          process_version_id: 'pv-w8', model_label: null }] })
    if (path === `/api/v2/worksheets/${WS}/publish` && method === 'POST') {
      fake.publishes += 1
      const missing = fake.rows.filter(r => !r.distance_status)
      if (missing.length)
        return err(route, 409, 'DISTANCE_STATUS_MISSING', { missing_count: missing.length,
          rows: missing.map(r => ({ wi_row_id: r.wi_row_id, seq_no: r.seq_no })) })
      fake.status = 'approved'
      return json(route, { worksheet_id: WS, status: 'approved' })
    }
    if (path === `/api/v2/worksheets/${WS}`) return json(route, fake.worksheet())
    if (path === `/api/v2/worksheets/${WS}/precedence`)
      return json(route, { mode: 'explicit', edges: [], groups: [], atomics: [], layout: null, revision_no: 1, derive_issue: null })
    if (path === `/api/v2/worksheets/${WS}/drafts`) return json(route, { worksheet_id: WS, items: [] })
    if (path === '/api/v2/wi-ai/status') return json(route, { enabled: false, available: false })
    if (path === '/api/v2/minimost/calculate')
      return json(route, { seq: 'GM', total_tmu: 10, total_seconds: 0.36, tech_line: 'A1 B0 G1' })
    if (path === '/api/v2/me') return json(route, ADMIN_ME)
    if (path === '/api/v2/rule-sets/active') return json(route, { id: 'rs-1', code: 'MINIMOST_FACTORY_V2', name_zh: 'v2' })
    if (path.startsWith('/api/v2/rule-sets/') && path.endsWith('/options')) return json(route, MOCK_OPTS)
    if (path === '/api/v2/cases') return json(route, MOCK_CASES)
    if (path === '/api/v2/audit-log') return json(route, { total: 0, items: [] })
    if (method === 'GET') return json(route, [])
    return json(route, { detail: `unexpected ${method} ${path}` }, 500)
  })
}

async function enterWorkspace(page: Page) {
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-4').click()  // ADR-041：工時表與距離在步驟 4
  await openSection(page, 'distance')
  await openSection(page, 'table')
  await expect(page.getByTestId('distance-panel')).toBeVisible()
}

/** ADR-041：工作站設置在步驟 1「工作站」。 */
async function gotoZoning(page: Page) {
  await page.getByTestId('ws-step-1').click()
  await expect(page.getByTestId('layout-block')).toBeVisible()
}

/** ADR-041 §3.5 修訂：在 DSX 調整後按「擷取目前設置」存成新版本（沒有手動新增區域）。 */
async function captureVersion(page: Page) {
  await gotoZoning(page)
  await expect(page.getByTestId('zone-add')).toHaveCount(0)
  await page.getByTestId('layout-open-edit').click()
  await expect(page.getByTestId('layout-session-modal')).toBeVisible()
  await expect(page.getByTestId('layout-session-iframe')).toHaveAttribute('src', /\/dsx-embed\/s\d+/)
  await page.getByTestId('layout-capture').click()
  await expect(page.getByTestId('layout-session-modal')).toHaveCount(0)
}

test('調整並擷取設置 → 歸區 → 算距離 → 套用 → 標無距離 → 存檔 → 核准通過', async ({ page }) => {
  const fake = new FakeDistance()
  await install(page, fake)
  await enterWorkspace(page)

  await gotoZoning(page)
  await expect(page.getByTestId('layout-version-label')).toContainText('還沒有工作站設置')
  await captureVersion(page)
  await expect(page.getByTestId('layout-msg')).toContainText('已存成第 1 版（1 個區域）')
  await expect(page.getByTestId('layout-version-label')).toContainText('第 1 版')
  await expect(page.getByTestId('zone-row').first()).toContainText('(30, 20, 90) cm')
  await expect(page.getByTestId('zone-row').first()).toContainText('Z-PICK-1')
  await expect(page.getByTestId('layout-operator')).toContainText('(0, 0, 95) cm（OP-1）')
  expect(fake.sessions).toEqual([{ mode: 'edit', layout_version_id: null }])
  expect(fake.captures).toEqual([{ session_id: 's1' }])
  expect(fake.closed).toEqual(['s1'])
  expect(fake.repins).toEqual([])  // 擷取後自動釘到新版，不必手動「改用新版」（ADR-047 D1）
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'distance')
  await expect(page.getByTestId('zones-moved')).toBeVisible()

  await page.getByTestId('object-zone').selectOption('lv-1-Z-PICK-1')
  await expect.poll(() => fake.assignments[VOCAB]).toBe('lv-1-Z-PICK-1')

  await page.getByTestId('distance-compute').click()
  const rows = page.getByTestId('distance-row')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0).getByTestId('suggestion-a0')).toContainText('42 cm')
  await expect(rows.nth(0).getByTestId('suggestion-a0')).toContainText('伸手')
  await expect(rows.nth(1).getByTestId('suggestion-a6')).toHaveAttribute('data-status', 'needs_ie')
  await expect(rows.nth(1).getByTestId('suggestion-a6')).toContainText('需 IE 裁決')
  // 有格位需 IE 裁決的列不能勾
  await expect(rows.nth(1).getByTestId('distance-pick')).toHaveCount(0)

  await rows.nth(0).getByTestId('distance-pick').check()
  await page.getByTestId('distance-apply').click()
  await expect(page.getByTestId('distance-msg')).toContainText('已套用 1 列')
  expect(fake.applies[0]).toEqual({ base_revision: 3, computed_at: NOW, wi_row_ids: ['r1'] })
  await expect(rows.nth(0).getByTestId('distance-status')).toContainText('已確認')

  // 缺「到哪裡」的 GM（r1）不能標無距離：鈕停用並說明；有目的地的 r2 可以標
  await expect(rows.nth(0).getByTestId('distance-mark-na')).toBeDisabled()
  await expect(rows.nth(0).getByTestId('distance-mark-na')).toHaveAttribute('title', /先補「到哪裡」/)
  await expect(rows.nth(1).getByTestId('distance-mark-na')).toBeEnabled()
  await expect(rows.nth(1).getByTestId('distance-mark-na')).toHaveAttribute('title', /手不移動（原地操作）/)
  await rows.nth(1).getByTestId('distance-mark-na').click()
  await expect(rows.nth(1).getByTestId('distance-status')).toContainText('此動作無距離（未儲存）')
  // 未存檔時步驟 4 不能核准（核准的是已存檔的版本）
  await page.getByTestId('ws-step-6').click()
  await expect(page.getByTestId('step4-save-first')).toBeVisible()
  await expect(page.getByTestId('step4-approve')).toBeDisabled()
  await page.getByTestId('ws-step-4').click()
  await page.getByRole('button', { name: '儲存', exact: true }).click()
  await expect(rows.nth(1).getByTestId('distance-status')).not.toContainText('未儲存')
  // 只帶改過的列的距離狀態（r1 沒帶 → 後端保留 confirmed）
  const saved = fake.saves[0].rows as Array<Record<string, unknown>>
  expect(saved.find(r => r.id === 'r2')?.distance_status).toBe('not_applicable')
  expect('distance_status' in (saved.find(r => r.id === 'r1') ?? {})).toBe(false)
  expect(fake.rows.map(r => r.distance_status)).toEqual(['confirmed', 'not_applicable'])

  // ADR-039 U4：核准在工時表頁步驟 4
  await page.getByTestId('ws-step-6').click()
  await expect(page.getByTestId('check-distance')).toHaveAttribute('data-ok', 'true')
  await page.getByTestId('step4-approve').click()
  await expect.poll(() => fake.status).toBe('approved')
  await expect(page.getByTestId('approve-error')).toHaveCount(0)
  await expect(page.getByTestId('case-context-bar')).toContainText('已核准')
})

test('缺距離狀態時核准鈕停用、列出原因，並指出是哪一列', async ({ page }) => {
  const fake = new FakeDistance()
  fake.rows[0].distance_status = 'manual'
  await install(page, fake)
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-6').click()
  await expect(page.getByTestId('check-distance')).toHaveAttribute('data-ok', 'false')
  // 畫面已知有列沒標距離 → 核准鈕停用並列原因（不用等後端擋）
  await expect(page.getByTestId('step4-approve')).toBeDisabled()
  await expect(page.getByTestId('approve-blocker-distance')).toContainText('還有 1 列沒標距離狀態')
  expect(fake.status).toBe('draft')
  // 指回步驟 4
  await page.getByTestId('approve-blocker-go-distance').click()
  await expect(page.getByTestId('ws-step-4')).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('distance-panel')).toBeVisible()
  // 指到該列：r1 有標 manual，r2 缺 → 第 2 列被標出
  await expect(page.locator('[data-testid="distance-row"][data-focus="true"]')).toHaveCount(1)
  await expect(page.getByTestId('distance-row').nth(1)).toHaveAttribute('data-focus', 'true')
})

test('已存的 GM＋無距離＋沒有「到哪裡」算未標：核准鈕停用、點原因跳到該列、距離表顯示「待補目的地」（ADR-049 T4）', async ({ page }) => {
  const fake = new FakeDistance()
  fake.rows[0].distance_status = 'not_applicable'  // r1：GM、沒有 to（後端核准 gate 會擋）
  fake.rows[1].distance_status = 'manual'
  await install(page, fake)
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-6').click()
  await expect(page.getByTestId('check-distance')).toHaveAttribute('data-ok', 'false')
  await expect(page.getByTestId('step4-approve')).toBeDisabled()
  await expect(page.getByTestId('approve-blocker-distance')).toContainText('還有 1 列沒標距離狀態')
  await page.getByTestId('approve-blocker-go-distance').click()
  await expect(page.getByTestId('distance-panel')).toBeVisible()
  await expect(page.locator('[data-testid="distance-row"][data-focus="true"]')).toHaveCount(1)
  await expect(page.getByTestId('distance-row').nth(0)).toHaveAttribute('data-focus', 'true')
  await expect(page.getByTestId('distance-unmarked')).toContainText('1')
  await expect(page.getByTestId('distance-row').nth(0).getByTestId('distance-to-missing')).toContainText('待補目的地')
  // 有目的地的 manual 列不受影響
  await expect(page.getByTestId('distance-row').nth(1).getByTestId('distance-to-missing')).toHaveCount(0)
})

test('擷取後自動改用新版；可手動改回自己名下的舊版、唯讀檢視歷史；DSX 連不到；套用 409 列出原因', async ({ page }) => {
  const fake = new FakeDistance()
  await install(page, fake)
  await enterWorkspace(page)

  await captureVersion(page)
  fake.assignments[VOCAB] = 'lv-1-Z-PICK-1'  // 螺絲已歸在第 1 版的 Z-PICK-1
  // 沒有變動就再擷取一次：不建新版
  await page.getByTestId('layout-open-edit').click()
  await page.getByTestId('layout-capture').click()
  await expect(page.getByTestId('layout-msg')).toContainText('和第 1 版完全相同，沒有建立新版本')
  expect(fake.versions).toHaveLength(1)

  // DSX 裡多了一個區域 → 存成第 2 版，這份工時表自動改用它（沒有「改用最新版」提示）
  fake.dsxZones.push({ code: 'Z-TOOL-1', name: '工具區', center: { x: 45, y: 10, z: 100 } })
  await page.getByTestId('layout-open-edit').click()
  await page.getByTestId('layout-capture').click()
  await expect(page.getByTestId('layout-msg')).toContainText('已存成第 2 版（2 個區域）')
  await expect(page.getByTestId('layout-version-label')).toContainText('第 2 版')
  await expect(page.getByTestId('layout-latest-hint')).toHaveCount(0)
  await expect(page.getByTestId('zone-row')).toHaveCount(2)
  expect(fake.repins).toEqual([])
  expect(fake.sessions.at(-1)).toEqual({ mode: 'edit', layout_version_id: null })

  // 檢視歷史（唯讀）：沒有「擷取」，關閉時通知 DSX
  await page.getByTestId('layout-versions-toggle').click()
  await expect(page.getByTestId('layout-version-row')).toHaveCount(2)
  await page.getByTestId('layout-view-1').click()
  await expect(page.getByTestId('layout-session-modal')).toContainText('唯讀')
  await expect(page.getByTestId('layout-capture')).toHaveCount(0)
  expect(fake.sessions.at(-1)).toEqual({ mode: 'view', layout_version_id: 'lv-1' })
  await page.getByTestId('layout-session-close').click()
  await expect(page.getByTestId('layout-session-modal')).toHaveCount(0)

  // 手動改回第 1 版，再改回第 2 版
  await page.getByTestId('layout-use-1').click()
  await expect(page.getByTestId('layout-msg')).toContainText('已改用第 1 版')
  await expect(page.getByTestId('layout-version-label')).toContainText('第 1 版')
  await expect(page.getByTestId('zone-row')).toHaveCount(1)
  await page.getByTestId('layout-use-2').click()
  await expect(page.getByTestId('layout-version-label')).toContainText('第 2 版')
  await expect(page.getByTestId('zone-row')).toHaveCount(2)
  expect(fake.repins).toEqual(['lv-1', 'lv-2'])

  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'distance')
  await page.getByTestId('distance-compute').click()
  fake.applyFail = { code: 'DISTANCE_NOT_APPLICABLE', detail: { row_count: 1, rows: [{ wi_row_id: 'r1', reason: 'zone_not_synced' }] } }
  await page.getByTestId('distance-row').nth(0).getByTestId('distance-pick').check()
  await page.getByTestId('distance-apply').click()
  await expect(page.getByTestId('distance-row').nth(0)).toHaveAttribute('data-flag', 'zone_not_synced')
  await expect(page.getByTestId('distance-row').nth(0)).toContainText('區域還沒有座標')

  fake.applyFail = { code: 'DISTANCE_SUGGESTION_CHANGED', detail: { row_count: 1, wi_row_ids: ['r1'] } }
  await page.getByTestId('distance-apply').click()
  await expect(page.getByTestId('distance-row').nth(0)).toHaveAttribute('data-flag', 'suggestion_changed')
  await expect(page.getByTestId('distance-row').nth(0)).toContainText('請按「算距離」後再確認')

  // DSX 連不到：開不起來，畫面說明原因（不是空白）
  fake.dsxDown = true
  await gotoZoning(page)
  await page.getByTestId('layout-open-edit').click()
  await expect(page.getByTestId('layout-msg')).toContainText('DSX')
  await expect(page.getByTestId('layout-session-modal')).toHaveCount(0)
})

test('admin 看到距離與身體動作設定並發布新版（ADR-040 D3；只影響之後新建的工時表）', async ({ page }) => {
  const fake = new FakeDistance()
  await install(page, fake)
  await enterWorkspace(page)
  const s = page.getByTestId('distance-settings')
  await expect(s.getByTestId('settings-current-person_z')).toHaveText('95 cm')
  await expect(s.getByTestId('settings-current-bend_below_cm')).toHaveText('50 cm')
  await expect(s.getByTestId('settings-current-overhead_above_cm')).toHaveText('150 cm')
  await expect(s).toContainText('只影響之後新建的工時表')
  await expect(page.getByTestId('settings-publish')).toBeDisabled()
  page.once('dialog', d => void d.accept())
  await page.getByTestId('settings-reach_foot_threshold_cm').fill('80')
  await page.getByTestId('settings-bend_below_cm').fill('45')
  await page.getByTestId('settings-publish').click()
  await expect(page.getByTestId('settings-msg')).toContainText('已發布')
  expect(fake.settingsPublished).toEqual([{ reach_foot_threshold_cm: 80, person_offset_cm: [0, 0, 95],
    body_height_cm: 170, bend_below_cm: 45, overhead_above_cm: 150 }])
  await expect(s).toContainText('V2')
})

test('不需距離檢查的舊工時表：區域與距離預設收起，可展開', async ({ page }) => {
  const fake = new FakeDistance()
  fake.checkRequired = false
  await install(page, fake)
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'distance')
  await expect(page.getByTestId('distance-unmarked')).toHaveText('2 列未標距離狀態')
  await expect(page.getByTestId('distance-row')).toHaveCount(0)
  await page.getByTestId('distance-toggle').click()
  await expect(page.getByTestId('distance-row')).toHaveCount(2)
})

test('在步驟 3（Level）按儲存後，「未存檔」標示會清掉，步驟 4 可以核准', async ({ page }) => {
  const fake = new FakeDistance()
  fake.rows.forEach((r) => { r.distance_status = 'manual' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('distance-row').nth(1).getByTestId('distance-mark-na').click()
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  await page.getByTestId('ws-step-5').click()
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  expect(fake.saves).toHaveLength(1)
  await page.getByTestId('ws-step-6').click()
  await expect(page.getByTestId('step4-approve')).toBeEnabled()
})

test('步驟 4 列出候選物件，合併到相近的正式詞彙（ADR-040 D2）；合併不算未存檔修改', async ({ page }) => {
  const fake = new FakeDistance()
  fake.rows.forEach((r) => { r.distance_status = 'manual' })
  await install(page, fake)
  let cands = [{ id: 'c-1', kind: 'part', name_zh: '螺絲M3', name_en: null, candidate_source: 'ai_inferred', row_count: 2, draft_row_count: 1,
    similar: [{ id: VOCAB, name_zh: '螺絲', name_en: null }] }]
  const merges: unknown[] = []
  await page.route(`**/api/v2/worksheets/${WS}/candidate-vocab`, (route) => route.fulfill({ json: cands }))
  await page.route('**/api/v2/vocab/c-1/merge', (route) => {
    merges.push(JSON.parse(route.request().postData() ?? '{}'))
    cands = []
    return route.fulfill({ json: { id: VOCAB, kind: 'part', name_zh: '螺絲', name_en: null, external_code: null,
      source_system: 'local', is_active: true, status: 'active', candidate_source: null } })
  })
  await enterWorkspace(page)
  await page.getByTestId('ws-step-6').click()
  const panel = page.getByTestId('candidate-vocab')
  await expect(panel.getByTestId('candidate-c-1')).toContainText('螺絲M3')
  await expect(panel.getByTestId('candidate-c-1')).toContainText('AI 推定')
  await expect(panel.getByTestId('candidate-c-1')).toContainText('零件')
  await panel.getByTestId(`candidate-merge-c-1-${VOCAB}`).click()
  await expect(panel.getByTestId('candidate-vocab-empty')).toBeVisible()
  expect(merges).toEqual([{ into_vocab_id: VOCAB }])
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
})

test('步驟 6 候選物件補翻譯名稱：待翻譯 → 機器翻譯待覆核；翻譯服務不可用時維持待翻譯；翻不出來可以自己填（ADR-040 D4）', async ({ page }) => {
  const fake = new FakeDistance()
  fake.rows.forEach((r) => { r.distance_status = 'manual' })
  await install(page, fake)
  let state: 'missing' | 'machine' = 'missing'
  let down = true
  const calls: unknown[] = []
  await page.route(`**/api/v2/worksheets/${WS}/candidate-vocab`, (route) => route.fulfill({ json: [{
    id: 'c-1', kind: 'part', name_zh: '機箱', name_en: state === 'machine' ? 'Chassis' : null, name_en_state: state,
    candidate_source: 'manual', row_count: 1, draft_row_count: 0, similar: [] }] }))
  await page.route('**/api/v2/vocab/translate-names', (route) => {
    calls.push(JSON.parse(route.request().postData() ?? '{}'))
    if (down) return route.fulfill({ json: { translated: [], skipped: [], remaining: 1, ai_error: 'unreachable' } })
    state = 'machine'
    return route.fulfill({ json: { translated: [{ id: 'c-1', name_en: 'Chassis' }], skipped: [], remaining: 0, ai_error: null } })
  })
  await enterWorkspace(page)
  await page.getByTestId('ws-step-6').click()
  const panel = page.getByTestId('candidate-vocab')
  await expect(panel.getByTestId('vocab-en-state-c-1')).toHaveText('待翻譯')
  await panel.getByTestId('candidate-translate').click()
  await expect(panel.getByTestId('candidate-translate-note')).toContainText('連不到翻譯服務')
  await expect(panel.getByTestId('vocab-en-state-c-1')).toHaveText('待翻譯')
  down = false
  await panel.getByTestId('candidate-translate').click()
  await expect(panel.getByTestId('vocab-en-state-c-1')).toHaveText('機器翻譯、待覆核')
  await expect(panel.getByTestId('candidate-c-1')).toContainText('Chassis')
  await expect(panel.getByTestId('candidate-translate-note')).toContainText('已翻譯 1 個')
  await expect(panel.getByTestId('candidate-translate')).toHaveCount(0)
  expect(calls).toEqual([{ ids: ['c-1'] }, { ids: ['c-1'] }])
  // 翻不出來或翻錯：按「修改名稱」自己填中文與英文名
  const patches: unknown[] = []
  await page.route('**/api/v2/vocab/c-1', (route) => {
    patches.push(JSON.parse(route.request().postData() ?? '{}'))
    return route.fulfill({ json: { id: 'c-1', kind: 'part', name_zh: '機箱', name_en: 'Server chassis', external_code: null,
      source_system: 'local', is_active: true, status: 'candidate', candidate_source: 'manual', name_en_state: 'unverified',
      name_zh_machine: false } })
  })
  await panel.getByTestId('vocab-name-edit-btn-c-1').click()
  await panel.getByTestId('vocab-name-en-c-1').fill('Server chassis')
  await panel.getByTestId('vocab-name-save-c-1').click()
  await expect.poll(() => patches).toEqual([{ name_en: 'Server chassis' }])  // 只送有改的欄位
})


test('名稱本身是英文的候選：中文名標「機器翻譯、待覆核」，可確認中文', async ({ page }) => {
  const fake = new FakeDistance()
  fake.rows.forEach((r) => { r.distance_status = 'manual' })
  await install(page, fake)
  let machine = true
  await page.route(`**/api/v2/worksheets/${WS}/candidate-vocab`, (route) => route.fulfill({ json: [{
    id: 'c-2', kind: 'part', name_zh: 'SATA 線', name_en: 'SATA Cable', name_en_state: 'original', name_zh_machine: machine,
    candidate_source: 'ai', row_count: 1, draft_row_count: 0, similar: [] }] }))
  const patches: unknown[] = []
  await page.route('**/api/v2/vocab/c-2', (route) => {
    patches.push(JSON.parse(route.request().postData() ?? '{}'))
    machine = false
    return route.fulfill({ json: { id: 'c-2', kind: 'part', name_zh: 'SATA 線', name_en: 'SATA Cable', external_code: null,
      source_system: 'local', is_active: true, status: 'candidate', candidate_source: 'ai', name_en_state: 'unverified',
      name_zh_machine: false } })
  })
  await enterWorkspace(page)
  await page.getByTestId('ws-step-6').click()
  const panel = page.getByTestId('candidate-vocab')
  await expect(panel.getByTestId('vocab-zh-machine-c-2')).toHaveText('中文：機器翻譯、待覆核')
  await expect(panel.getByTestId('candidate-c-2')).toContainText('SATA Cable')
  await panel.getByTestId('vocab-zh-confirm-c-2').click()
  await expect.poll(() => patches).toEqual([{ confirm_name_zh: true }])
  await expect(panel.getByTestId('vocab-zh-machine-c-2')).toHaveCount(0)
})

test('步驟 2 解析結果 → 步驟 3 物件複選歸區、自動算 A、B → 前往步驟 4（ADR-040 V3、ADR-041）', async ({ page }) => {
  const fake = new FakeDistance()
  fake.addVersion([{ code: 'Z-PICK-1', name: '料盒區', center: { x: 0, y: 40, z: 30 } }])
  const draft = (id: string, text: string) => ({
    id, worksheet_id: WS, group_key: 'g1', order_in_group: 0, sort_order: 1, source: 'ai_service', status: 'pending',
    content: { hand: 'RH', frequency: 1, narrative: text, from_vocab_id: 'v-bin', to_vocab_id: null, object_vocab_id: VOCAB,
      cycle: { seq: 'GM', a0: { reach_cm: 0 }, g2: { g_code: 'g_simple' } } },
    ai_candidates: null, ai_parse_run_id: null, import_row_id: null, source_revision: 3, source_rule_set_id: 'rs-1',
    created_by: 'IEC141289', created_at: NOW, updated_by: null, updated_at: NOW, confirmed_by: null, confirmed_at: null,
    committed_by: null, committed_at: null, committed_row_id: null, stale_reason: null,
    parse_snapshot: { complete: true, objects: {
      object_vocab_id: { text: '螺絲', vocab_id: VOCAB, candidate: false },
      from_vocab_id: { text: '料盒', vocab_id: 'v-bin', candidate: true } } },
  })
  const drafts = [draft('d1', '拿螺絲'), draft('d2', '再拿螺絲')]
  const computes: unknown[] = []
  await install(page, fake)
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, (route) => route.fulfill({ json: { worksheet_id: WS, items: drafts } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects`, (route) => route.fulfill({ json: {
    worksheet_id: WS, sku_id: SKU, drafts_without_object: 1, objects: [
      { vocab_item_id: 'v-bin', kind: 'place', name_zh: '料盒', name_en: null, roles: ['from'], draft_count: 2,
        zone_id: fake.assignments['v-bin'] ?? null, candidate: true },
      { vocab_item_id: VOCAB, kind: 'part', name_zh: '螺絲', name_en: null, roles: ['object'], draft_count: 2,
        zone_id: fake.assignments[VOCAB] ?? null, candidate: false }] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/compute-distances`, (route) => {
    computes.push(JSON.parse(route.request().postData() ?? '{}'))
    const slot = (s: string, d: number, field: string) => ({ slot: s, status: 'suggested', field, distance_cm: d, reason: null,
      start: { source: 'person_offset' }, end: { source: 'zone_center' } })
    return route.fulfill({ json: { worksheet_id: WS, rows: [
      { draft_id: 'd1', status: 'computed', distance_status: 'confirmed',
        slots: [slot('a0', 117, 'foot_cm'), slot('a3', 42, 'reach_cm'), slot('a6', 30, 'reach_cm')],
        b: [{ slot: 'b1', status: 'suggested', b_code: 'b_bend', z_cm: 30, reason: 'below_bend', applied: true },
            { slot: 'b4', status: 'needs_ie', b_code: null, z_cm: 170, reason: 'above_overhead', applied: false }] },
      { draft_id: 'd2', status: 'computed', distance_status: null,
        slots: [{ slot: 'a0', status: 'unavailable', field: null, distance_cm: null, reason: 'not_assigned' }], b: [] }] } })
  })
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()

  await page.getByTestId('ws-step-2').click()  // 輸入步驟下方顯示解析結果
  const parsed = page.getByTestId('parse-row')
  await expect(parsed).toHaveCount(2)
  await expect(parsed.nth(0).getByTestId('parse-from')).toContainText('料盒')

  // 步驟名後的數字＝還有幾件事要處理（ADR-041 §2.1）：2 個物件未歸區
  await expect(page.getByTestId('ws-step-3-todo')).toHaveText('2')
  await page.getByTestId('ws-step-3').click()
  await expect(page.getByTestId('zoning-no-object')).toContainText('1 列沒有物件')
  await expect(page.getByTestId('zoning-filter-inferred')).toHaveCount(0)  // ADR-043 D4：沒有「AI 推定」篩選
  await page.getByTestId('zoning-filter-unassigned').click()
  await expect(page.getByTestId('zoning-object')).toHaveCount(2)
  await page.getByTestId('zoning-filter-all').click()
  for (const cb of await page.getByTestId('zoning-pick').all()) await cb.check()
  await page.getByTestId('zoning-zone').selectOption('lv-1-Z-PICK-1')
  await page.getByTestId('zoning-assign').click()
  await expect(page.getByTestId('zoning-msg')).toContainText('已設定 2 個物件的區域，並重新計算待確認的列')
  expect(fake.assignments).toMatchObject({ 'v-bin': 'lv-1-Z-PICK-1', [VOCAB]: 'lv-1-Z-PICK-1' })

  expect(computes).toEqual([{}])  // 歸區後自動重算（ADR-041 §2.5）
  await expect(page.getByTestId('ws-step-3-todo')).toHaveCount(0)
  await page.getByTestId('compute-run').click()
  await expect(page.getByTestId('compute-msg')).toContainText('已計算 2 列，其中 1 列距離全部算出')
  const rows = page.getByTestId('compute-row')
  await expect(rows.nth(0).getByTestId('compute-a0')).toContainText('117 cm（走動）')
  await expect(rows.nth(0).getByTestId('compute-b1')).toContainText('彎腰 (z=30 cm)')
  await expect(rows.nth(0).getByTestId('compute-b4')).toContainText('需 IE 裁決')
  await expect(rows.nth(1).getByTestId('compute-a0')).toContainText('物件還沒指定區域')
  await expect(rows.nth(0)).toHaveAttribute('data-status', 'confirmed')
  expect(computes).toEqual([{}, {}])
  await page.getByTestId('compute-to-review').click()
  await expect(page.getByTestId('ws-step-4')).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('draft-area')).toBeVisible()
})

test('步驟 3：一個物件只出現一次、零件只當到哪裡用治具區、歸錯區要重歸、候選改類別、多治具指定預設（ADR-043 D1–D3）', async ({ page }) => {
  const fake = new FakeDistance()
  const cats = [CAT, { ...CAT, id: 'cat-tool', code: 'tool', name_zh: '工具區' }, { ...CAT, id: 'cat-fix', code: 'fixture', name_zh: '治具區' }]
  fake.versions.push({ id: 'lv-1', version_no: 1, base: null, zones: [
    { id: 'z-pick', layout_version_id: 'lv-1', category_id: 'cat-pick', name: '拿料區', dsx_zone_code: 'PICK', center: { x: 30, y: 20, z: 90 }, dsx_objects: [] },
    { id: 'z-tool', layout_version_id: 'lv-1', category_id: 'cat-tool', name: '工具區', dsx_zone_code: 'TOOL', center: { x: -30, y: 20, z: 100 }, dsx_objects: [] },
    { id: 'z-fix1', layout_version_id: 'lv-1', category_id: 'cat-fix', name: '治具一', dsx_zone_code: 'FIX1', center: { x: 0, y: 40, z: 90 }, dsx_objects: [] },
    { id: 'z-fix2', layout_version_id: 'lv-1', category_id: 'cat-fix', name: '治具二', dsx_zone_code: 'FIX2', center: { x: 0, y: 60, z: 90 }, dsx_objects: [] },
  ] })
  fake.pinnedId = 'lv-1'  // 工時表本來就釘著這一版（ADR-047：不再自動釘 SKU 最新版）
  let kind = 'part'
  let fixture: string | null = null
  const patches: unknown[] = []
  const fixtures: unknown[] = []
  await install(page, fake)
  await page.route('**/api/v2/zone-categories', (route) => route.fulfill({ json: cats }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, (route) => route.fulfill({ json: { worksheet_id: WS, items: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/compute-distances`, (route) => route.fulfill({ json: { worksheet_id: WS, rows: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects`, (route) => route.fulfill({ json: {
    worksheet_id: WS, sku_id: SKU, drafts_without_object: 0, fixture_zone_ids: ['z-fix1', 'z-fix2'], default_fixture_zone_id: fixture,
    objects: [
      { vocab_item_id: 'v-rail', kind: 'part', name_zh: '滑軌', name_en: null, roles: ['object', 'to'], draft_count: 9,
        zone_id: 'z-pick', candidate: false, needs_zone: true, zone_ok: true },
      { vocab_item_id: 'v-board', kind: 'part', name_zh: '主板', name_en: null, roles: ['to'], draft_count: 2,
        zone_id: null, candidate: false, needs_zone: false, zone_ok: true },
      { vocab_item_id: 'v-screw', kind: 'part', name_zh: '螺絲', name_en: null, roles: ['object'], draft_count: 3,
        zone_id: 'z-tool', candidate: false, needs_zone: true, zone_ok: false },
      { vocab_item_id: 'c-driver', kind, name_zh: '電動起子', name_en: null, roles: ['object'], draft_count: 1,
        zone_id: kind === 'part' ? 'z-pick' : null, candidate: true, needs_zone: true, zone_ok: true },
    ] } }))
  await page.route('**/api/v2/vocab/c-driver', (route) => {
    const b = JSON.parse(route.request().postData() ?? '{}')
    patches.push(b)
    if (!b.clear_conflicting_zones) return route.fulfill({ status: 409, json: { error: { code: 'CONFLICT', message: 'x',
      detail: { code: 'VOCAB_KIND_ZONES_CONFLICT', count: 1, layout_version_ids: ['lv-1'] } } } })
    kind = b.kind
    return route.fulfill({ json: { id: 'c-driver', kind } })
  })
  // 滑軌在草稿裡當目標物：後端不讓它改成「手」（只有從哪裡／到哪裡能放手）
  await page.route('**/api/v2/vocab/v-rail', (route) => route.fulfill({ status: 409, json: { error: { code: 'VOCAB_KIND_FIELD_CONFLICT', message: 'x',
    detail: { code: 'VOCAB_KIND_FIELD_CONFLICT', id: 'v-rail', fields: ['object_vocab_id'] } } } }))
  await page.route(`**/api/v2/worksheets/${WS}/default-fixture`, (route) => {
    fixture = JSON.parse(route.request().postData() ?? '{}').zone_id
    fixtures.push(fixture)
    return route.fulfill({ json: { worksheet_id: WS, default_fixture_zone_id: fixture } })
  })
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-3').click()

  const objs = page.getByTestId('zoning-object')
  await expect(objs).toHaveCount(4)
  await expect(page.getByTestId('zoning-counts')).toContainText('1 個要處理')  // 只有歸錯區的螺絲
  await expect(objs.filter({ hasText: '滑軌' })).toContainText('目標物/到哪裡')
  await expect(objs.filter({ hasText: '主板' }).getByTestId('zoning-zone-name')).toHaveText('用治具區座標')
  await expect(objs.filter({ hasText: '螺絲' }).getByTestId('zoning-zone-name')).toContainText('要重新指定區域')
  await page.getByTestId('zoning-filter-unassigned').click()
  await expect(objs).toHaveCount(1)
  await page.getByTestId('zoning-filter-all').click()
  // 勾了零件：區域只剩拿料區
  await objs.filter({ hasText: '螺絲' }).getByTestId('zoning-pick').check()
  await expect(page.getByTestId('zoning-zone').locator('option')).toHaveText(['未指定區域', '拿料區 · PICK'])
  // 候選 analyst 可改；正式詞彙 approver 以上也能在這裡改（測試身分是 admin）
  await expect(objs.filter({ hasText: '滑軌' }).locator('select[data-testid=zoning-kind]')).toHaveCount(1)
  // 類別選單有「手」（後端允許改成 hand）
  await expect(objs.filter({ hasText: '電動起子' }).getByTestId('zoning-kind').locator('option')).toHaveText(['零件', '工具', '地點', '手'])
  // 會清掉已指定的區域：先問（說清是哪個物件、哪個區域），按確定才帶 clear_conflicting_zones
  let asked = ''
  page.once('dialog', (d) => { asked = d.message(); void d.accept() })
  await objs.filter({ hasText: '電動起子' }).getByTestId('zoning-kind').selectOption('tool')
  await expect(page.getByTestId('zoning-msg')).toContainText('清掉它在「拿料區」的指定區域')
  expect(asked).toContain('「電動起子」')
  expect(asked).toContain('拿料區')
  expect(patches).toEqual([{ kind: 'tool', clear_conflicting_zones: false }, { kind: 'tool', clear_conflicting_zones: true }])
  // 改成「手」被後端擋下（格位放不下）：畫面顯示白話說明，不是代碼
  await objs.filter({ hasText: '滑軌' }).getByTestId('zoning-kind').selectOption('hand')
  await expect(page.getByTestId('zoning-msg')).toContainText('草稿裡有格位不能放這個類別')
  await expect(page.getByTestId('zoning-msg')).not.toContainText('VOCAB_KIND_FIELD_CONFLICT')
  // 多個治具區：指定預設治具
  await page.getByTestId('zoning-fixture-select').selectOption('z-fix2')
  await expect(page.getByTestId('zoning-msg')).toContainText('已設定預設治具')
  expect(fixtures).toEqual(['z-fix2'])
})

test('步驟 3：新出現的先列、沿用上一版的收起；相似提示「是」合併、「不是」不再問（ADR-043 D5）', async ({ page }) => {
  const fake = new FakeDistance()
  fake.addVersion([{ code: 'PICK', name: '拿料區', center: { x: 30, y: 20, z: 90 } }])
  let similar = true
  const merges: unknown[] = []
  const notSame: unknown[] = []
  await install(page, fake)
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, (route) => route.fulfill({ json: { worksheet_id: WS, items: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/compute-distances`, (route) => route.fulfill({ json: { worksheet_id: WS, rows: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects`, (route) => route.fulfill({ json: {
    worksheet_id: WS, sku_id: SKU, drafts_without_object: 0, fixture_zone_ids: [], default_fixture_zone_id: null,
    objects: [
      { vocab_item_id: 'c-card', kind: 'part', name_zh: 'K2X card', name_en: null, roles: ['object'], draft_count: 1,
        zone_id: null, candidate: true, needs_zone: true, zone_ok: true, carried: false,
        similar: similar ? [{ vocab_item_id: 'v-k2x', name_zh: 'K2X', name_en: null, kind: 'part', candidate: false, mergeable: true }] : [] },
      { vocab_item_id: 'v-k2x', kind: 'part', name_zh: 'K2X', name_en: null, roles: ['object'], draft_count: 5,
        zone_id: 'lv-1-PICK', candidate: false, needs_zone: true, zone_ok: true, carried: true, similar: [] },
      { vocab_item_id: 'v-rail', kind: 'part', name_zh: '滑軌', name_en: null, roles: ['object'], draft_count: 3,
        zone_id: 'lv-1-PICK', candidate: false, needs_zone: true, zone_ok: true, carried: true, similar: [] },
    ] } }))
  await page.route('**/api/v2/vocab/c-card/merge', (route) => { merges.push(JSON.parse(route.request().postData() ?? '{}'))
    return route.fulfill({ json: { id: 'v-k2x' } }) })
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects/not-same`, (route) => {
    const b = JSON.parse(route.request().postData() ?? '{}')
    notSame.push(b); similar = false
    return route.fulfill({ json: b }) })
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-3').click()

  await expect(page.getByTestId('zoning-new-title')).toHaveText('這版新出現（1）')
  await expect(page.getByTestId('zoning-new').getByTestId('zoning-object')).toHaveCount(1)
  const carried = page.getByTestId('zoning-carried')
  await expect(carried).toContainText('沿用上一版（2，0 個要處理）')
  await expect(carried).not.toHaveAttribute('open', '')  // 沒有要處理的：收起
  const sim = page.getByTestId('zoning-similar')
  await expect(sim).toContainText('是不是上一版的「K2X」？')
  await sim.getByTestId('zoning-similar-yes').click()
  await expect(page.getByTestId('zoning-msg')).toContainText('已合併')
  expect(merges).toEqual([{ into_vocab_id: 'v-k2x' }])
  await page.getByTestId('zoning-similar-no').click()
  await expect(page.getByTestId('zoning-similar')).toHaveCount(0)
  expect(notSame).toEqual([{ vocab_item_id: 'c-card', other_vocab_item_id: 'v-k2x' }])
})


test('步驟 3：篩類別／只看未指定／搜尋、Shift 連選、拖拉框選、全選後放到區域', async ({ page }) => {
  const fake = new FakeDistance()
  const cats = [CAT, { ...CAT, id: 'cat-tool', code: 'tool', name_zh: '工具區' }]
  fake.versions.push({ id: 'lv-1', version_no: 1, base: null, zones: [
    { id: 'z-pick', layout_version_id: 'lv-1', category_id: 'cat-pick', name: '拿料區', dsx_zone_code: 'PICK', center: { x: 30, y: 20, z: 90 }, dsx_objects: [] },
    { id: 'z-tool', layout_version_id: 'lv-1', category_id: 'cat-tool', name: '工具區', dsx_zone_code: 'TOOL', center: { x: -30, y: 20, z: 100 }, dsx_objects: [] },
  ] })
  fake.pinnedId = 'lv-1'  // 工時表本來就釘著這一版（ADR-047：不再自動釘 SKU 最新版）
  const obj = (id: string, kind: string, zh: string, en: string, extra: Record<string, unknown> = {}) => ({
    vocab_item_id: id, kind, name_zh: zh, name_en: en, roles: ['object'], draft_count: 1, zone_id: null,
    candidate: false, needs_zone: kind !== 'hand', zone_ok: true, ...extra })
  const objects = [
    obj('v-screw', 'part', '螺絲', 'Screw'), obj('v-rail', 'part', '滑軌', 'Rail'), obj('v-bat', 'part', '電池', 'Battery', { zone_id: 'z-pick' }),
    obj('v-driver', 'tool', '電動起子', 'Driver'), obj('v-bin', 'place', '料盒', 'Bin'), obj('v-lh', 'hand', '左手', 'Left hand'),
    obj('v-wire', 'part', '線材', 'Wire', { carried: true }), obj('v-jig', 'place', '治具', 'Jig', { carried: true, zone_id: 'z-pick' }),
  ]
  await install(page, fake)
  await page.route('**/api/v2/zone-categories', (route) => route.fulfill({ json: cats }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, (route) => route.fulfill({ json: { worksheet_id: WS, items: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/compute-distances`, (route) => route.fulfill({ json: { worksheet_id: WS, rows: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects`, (route) => route.fulfill({ json: {
    worksheet_id: WS, sku_id: SKU, drafts_without_object: 0, fixture_zone_ids: [], default_fixture_zone_id: null, objects } }))
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-3').click()

  const rows = page.getByTestId('zoning-object')
  const count = page.getByTestId('zoning-picked-count')
  await expect(rows).toHaveCount(8)
  await expect(page.getByTestId('zoning-select-hint')).toContainText('Shift')

  // 篩類別：按鈕上有數量；兩段（新出現／沿用）都套用
  await expect(page.getByTestId('zoning-kind-part')).toHaveText('✓ 零件 (4)')
  await expect(page.getByTestId('zoning-kind-tool')).toHaveText('✓ 工具 (1)')
  await expect(page.getByTestId('zoning-kind-place')).toHaveText('✓ 地點 (2)')
  await expect(page.getByTestId('zoning-kind-hand')).toHaveText('✓ 手 (1)')
  await expect(page.getByTestId('zoning-kind-other')).toHaveCount(0)  // 沒有「其他」類別的物件就不顯示
  await page.getByTestId('zoning-kind-hand').click()
  await expect(rows).toHaveCount(7)
  await page.getByTestId('zoning-kind-place').click()
  await expect(rows).toHaveCount(5)  // 治具（沿用）也被篩掉
  await expect(page.getByTestId('zoning-carried').getByTestId('zoning-object')).toHaveCount(1)
  await page.getByTestId('zoning-kind-hand').click()
  await page.getByTestId('zoning-kind-place').click()
  await expect(rows).toHaveCount(8)

  // 只看還沒指定區域的；類別數量跟著變
  await page.getByTestId('zoning-filter-unassigned').click()
  await expect(rows).toHaveCount(5)  // 螺絲、滑軌、起子、料盒、線材（手不用歸區、電池與治具已指定）
  await expect(page.getByTestId('zoning-kind-part')).toHaveText('✓ 零件 (3)')
  await expect(page.getByTestId('zoning-kind-hand')).toHaveText('✓ 手 (0)')
  await page.getByTestId('zoning-filter-all').click()

  // 搜尋：中文與英文
  await page.getByTestId('zoning-search').fill('螺')
  await expect(rows).toHaveCount(1)
  await page.getByTestId('zoning-search').fill('wire')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('線材')
  await page.getByTestId('zoning-search').fill('')
  await expect(rows).toHaveCount(8)

  // Shift 連選：第 1 列點一下，再 Shift+點第 3 列 → 1~3 列
  const picks = page.getByTestId('zoning-pick')
  await picks.nth(0).click()
  await expect(count).toHaveText('已勾選 1 個')
  await picks.nth(2).click({ modifiers: ['Shift'] })
  await expect(count).toHaveText('已勾選 3 個')
  await expect(page.locator('[data-testid=zoning-object][data-picked=true]')).toHaveCount(3)
  await page.getByTestId('zoning-pick-clear').click()
  await expect(count).toHaveText('已勾選 0 個')
  // 點列上的空白處也能勾（不是只有方框）
  await rows.nth(1).locator('span.flex-1').click()
  await expect(count).toHaveText('已勾選 1 個')
  await page.getByTestId('zoning-pick-clear').click()

  // 拖拉框選：從第 2 列（滑軌，從物件上開始）拖到第 4 列（起子）→ 2~4 列
  const center = async (i: number) => {
    const b = (await rows.nth(i).locator('span.flex-1').boundingBox())!
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 }
  }
  const p2 = await center(1)
  const p4 = await center(3)
  await page.mouse.move(p2.x, p2.y)
  await page.mouse.down()
  await page.mouse.move(p2.x + 2, p2.y + 1)  // 沒超過 4px 不算拖拉
  await expect(page.getByTestId('zoning-marquee')).toHaveCount(0)
  await page.mouse.move(p4.x, p4.y, { steps: 8 })
  await expect(page.getByTestId('zoning-marquee')).toBeVisible()
  await page.mouse.up()
  await expect(page.getByTestId('zoning-marquee')).toHaveCount(0)
  await expect(count).toHaveText('已勾選 3 個')
  await expect(rows.nth(0)).not.toHaveAttribute('data-picked', 'true')
  for (const i of [1, 2, 3]) await expect(rows.nth(i)).toHaveAttribute('data-picked', 'true')
  // 勾到零件＋工具：沒有一個區域放得下，會說明原因
  await expect(page.getByTestId('zoning-no-common-zone')).toContainText('零件 2、工具 1')
  // 下拉只列放得下全部勾選的區域：零件＋工具沒有交集，所以選不到任何區，也不會送出 assign。
  // （cannotPlace 預檢在下拉已先過濾時無法從畫面觸發，它是下拉之外的第二道防線，這裡不測。）
  await expect(page.getByTestId('zoning-zone').locator('option')).toHaveText(['未指定區域'])
  await expect(page.getByTestId('zoning-assign')).toBeDisabled()
  expect(fake.assignments).toEqual({})
  // Ctrl 拖拉＝取消勾選：只框第 3 列（電池）
  const p3 = await center(2)
  await page.keyboard.down('Control')
  await page.mouse.move(p3.x - 20, p3.y)
  await page.mouse.down()
  await page.mouse.move(p3.x + 20, p3.y, { steps: 5 })
  await page.mouse.up()
  await page.keyboard.up('Control')
  await expect(count).toHaveText('已勾選 2 個')
  await expect(rows.nth(2)).not.toHaveAttribute('data-picked', 'true')
  // Ctrl 反向拖拉（從下往上、從右往左）也是取消：從第 4 列（起子）往上框到第 3 列
  const p4b = await center(3)
  await page.keyboard.down('Control')
  await page.mouse.move(p4b.x + 20, p4b.y)
  await page.mouse.down()
  await page.mouse.move(p3.x - 20, p3.y, { steps: 5 })
  await page.mouse.up()
  await page.keyboard.up('Control')
  await expect(count).toHaveText('已勾選 1 個')
  await expect(rows.nth(3)).not.toHaveAttribute('data-picked', 'true')
  await expect(rows.nth(1)).toHaveAttribute('data-picked', 'true')
  // 內部有按鈕／下拉的地方不啟動框選：在類別下拉上按下去拖，不會有框
  await page.getByTestId('zoning-pick-clear').click()
  const sel = (await rows.nth(0).getByTestId('zoning-kind').boundingBox())
  if (sel) {
    await page.mouse.move(sel.x + 2, sel.y + 2)
    await page.mouse.down()
    await page.mouse.move(p4.x, p4.y, { steps: 5 })
    await expect(page.getByTestId('zoning-marquee')).toHaveCount(0)
    await page.mouse.up()
  }
  await expect(count).toHaveText('已勾選 0 個')

  // 全選後篩掉一部分：看不到的勾選保留，放區只對看得到的生效，按鈕上顯示實際數量
  await page.getByTestId('zoning-pick-all').click()
  await expect(count).toHaveText('已勾選 7 個')  // 手不能指定區域，全選不含手
  for (const k of ['hand', 'tool', 'place']) await page.getByTestId(`zoning-kind-${k}`).click()
  await expect(rows).toHaveCount(4)  // 4 個零件
  await expect(page.getByTestId('zoning-picked-hidden')).toContainText('3 個被篩掉')
  await expect(page.getByTestId('zoning-assign')).toContainText('(4)')
  await expect(page.getByTestId('zoning-zone').locator('option')).toHaveText(['未指定區域', '拿料區 · PICK'])
  await page.getByTestId('zoning-zone').selectOption('z-pick')
  await page.getByTestId('zoning-assign').click()
  await expect(page.getByTestId('zoning-msg')).toContainText('已設定 4 個物件的區域')
  expect(Object.keys(fake.assignments).sort()).toEqual(['v-bat', 'v-rail', 'v-screw', 'v-wire'])
  expect(Object.values(fake.assignments).every(z => z === 'z-pick')).toBe(true)
  await expect(count).toHaveText('已勾選 3 個')  // 看不到的 3 個勾選還在
})

test('步驟 3：全選只選看得到的（不含收起的沿用段、不含手）；未知類別歸「其他」', async ({ page }) => {
  const fake = new FakeDistance()
  fake.versions.push({ id: 'lv-1', version_no: 1, base: null, zones: [
    { id: 'z-pick', layout_version_id: 'lv-1', category_id: 'cat-pick', name: '拿料區', dsx_zone_code: 'PICK', center: { x: 30, y: 20, z: 90 }, dsx_objects: [] },
  ] })
  fake.pinnedId = 'lv-1'  // 工時表本來就釘著這一版（ADR-047：不再自動釘 SKU 最新版）
  const obj = (id: string, kind: string, zh: string, en: string, extra: Record<string, unknown> = {}) => ({
    vocab_item_id: id, kind, name_zh: zh, name_en: en, roles: ['object'], draft_count: 1, zone_id: null,
    candidate: false, needs_zone: kind !== 'hand', zone_ok: true, ...extra })
  const objects = [
    obj('v-screw', 'part', '螺絲', 'Screw'), obj('v-lh', 'hand', '左手', 'Left hand'), obj('v-odd', 'gadget', '怪東西', 'Odd'),
    obj('v-wire', 'part', '線材', 'Wire', { carried: true, zone_id: 'z-pick' }),  // 已歸區的沿用物件：沿用段預設收起
  ]
  await install(page, fake)
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, (route) => route.fulfill({ json: { worksheet_id: WS, items: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects`, (route) => route.fulfill({ json: {
    worksheet_id: WS, sku_id: SKU, drafts_without_object: 0, fixture_zone_ids: [], default_fixture_zone_id: null, objects } }))
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-3').click()

  const count = page.getByTestId('zoning-picked-count')
  await expect(page.getByTestId('zoning-carried')).not.toHaveAttribute('open', '')
  await expect(page.getByTestId('zoning-kind-other')).toHaveText('✓ 其他 (1)')
  await page.getByTestId('zoning-pick-all').click()
  await expect(count).toHaveText('已勾選 2 個')  // 螺絲、怪東西；不含手、不含收起的線材
  await expect(page.locator('[data-testid=zoning-object][data-picked=true]')).toHaveCount(2)
  // 展開沿用段後再全選：多了線材，仍然沒有手
  await page.getByTestId('zoning-carried').locator('summary').click()
  await page.getByTestId('zoning-pick-all').click()
  await expect(count).toHaveText('已勾選 3 個')
  // 收起後，沿用段裡的勾選不算「看得到」：放區只對螺絲與怪東西
  await page.getByTestId('zoning-carried').locator('summary').click()
  await expect(page.getByTestId('zoning-assign')).toContainText('(2)')
  await expect(page.getByTestId('zoning-picked-hidden')).toContainText('1 個被篩掉')
  // 「其他」鈕可以篩掉
  await page.getByTestId('zoning-kind-other').click()
  await expect(page.getByTestId('zoning-object')).toHaveCount(3)  // 螺絲、左手、線材（收起的列仍在 DOM）；怪東西被篩掉
  await expect(page.getByTestId('zoning-assign')).toContainText('(1)')
})

/** 步驟 3 的共用起手式：只有「物件清單」會依 fake.assignments 變（模擬後端把要處理的排前面）。 */
async function openZoning(page: Page, fake: FakeDistance, objects: () => unknown[]) {
  fake.versions.push({ id: 'lv-1', version_no: 1, base: null, zones: [
    { id: 'z-pick', layout_version_id: 'lv-1', category_id: 'cat-pick', name: '拿料區', dsx_zone_code: 'PICK', center: { x: 30, y: 20, z: 90 }, dsx_objects: [] },
  ] })
  fake.pinnedId = 'lv-1'  // 工時表本來就釘著這一版（ADR-047：不再自動釘 SKU 最新版）
  await install(page, fake)
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, (route) => route.fulfill({ json: { worksheet_id: WS, items: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/compute-distances`, (route) => route.fulfill({ json: { worksheet_id: WS, rows: [] } }))
  await page.route(`**/api/v2/worksheets/${WS}/drafts/objects`, (route) => route.fulfill({ json: {
    worksheet_id: WS, sku_id: SKU, drafts_without_object: 0, fixture_zone_ids: [], default_fixture_zone_id: null, objects: objects() } }))
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('距離測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-3').click()
}

const zobj = (id: string, kind: string, zh: string, extra: Record<string, unknown> = {}) => ({
  vocab_item_id: id, kind, name_zh: zh, name_en: null, roles: ['object'], draft_count: 1, zone_id: null,
  candidate: false, needs_zone: kind !== 'hand', zone_ok: true, ...extra })

test('步驟 3：框選拖拉中就高亮、勾選數即時更新；取消指定後那一列留在原位', async ({ page }) => {
  const fake = new FakeDistance()
  const base = [zobj('v-a', 'part', '螺絲'), zobj('v-b', 'part', '滑軌'), zobj('v-c', 'part', '電池'), zobj('v-d', 'part', '線材')]
  // 模擬後端：還沒指定的排前面、已指定的排後面（這就是列會跳來跳去的原因）
  const objects = () => {
    const withZone = base.map(o => ({ ...o, zone_id: fake.assignments[o.vocab_item_id] ?? null }))
    return [...withZone.filter(o => !o.zone_id), ...withZone.filter(o => o.zone_id)]
  }
  await openZoning(page, fake, objects)
  const rows = page.getByTestId('zoning-object')
  const count = page.getByTestId('zoning-picked-count')
  await expect(rows).toHaveCount(4)

  // 拖拉到一半（滑鼠還沒放開）：被框到的列已高亮、數字已更新
  const center = async (i: number) => {
    const b = (await rows.nth(i).locator('span.flex-1').boundingBox())!
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 }
  }
  const p1 = await center(0)
  const p3 = await center(2)
  await page.mouse.move(p1.x, p1.y)
  await page.mouse.down()
  await page.mouse.move(p3.x, p3.y, { steps: 8 })
  await expect(page.getByTestId('zoning-marquee')).toBeVisible()
  await expect(count).toHaveText('已勾選 3 個')
  for (const i of [0, 1, 2]) await expect(rows.nth(i)).toHaveAttribute('data-picked', 'true')
  await expect(rows.nth(3)).not.toHaveAttribute('data-picked', 'true')
  // 往回拖：第 3 列不再被框到，高亮跟著退掉
  const p2 = await center(1)
  await page.mouse.move(p2.x, p2.y, { steps: 5 })
  await expect(count).toHaveText('已勾選 2 個')
  await expect(rows.nth(2)).not.toHaveAttribute('data-picked', 'true')
  await page.mouse.up()
  await expect(count).toHaveText('已勾選 2 個')
  await page.getByTestId('zoning-pick-clear').click()

  // 指定第 1 列（螺絲）後，再取消指定：順序一直是 螺絲、滑軌、電池、線材
  const names = () => rows.locator('span.flex-1').allTextContents().then(xs => xs.map(x => x.trim()))
  await rows.nth(0).getByTestId('zoning-pick').check()
  await page.getByTestId('zoning-zone').selectOption('z-pick')
  await page.getByTestId('zoning-assign').click()
  await expect(page.getByTestId('zoning-msg')).toContainText('已設定 1 個物件的區域')
  expect(await names()).toEqual(['螺絲', '滑軌', '電池', '線材'])  // 已指定的沒有跳到最後
  await rows.nth(0).getByTestId('zoning-pick').check()
  await page.getByTestId('zoning-unassign').click()
  await expect(page.getByTestId('zoning-msg')).toContainText('1 個物件')
  expect(await names()).toEqual(['螺絲', '滑軌', '電池', '線材'])
  expect(fake.assignments['v-a'] ?? null).toBeNull()
})

test('步驟 3：類別鈕用 ✓／○ 與「已隱藏」文字表示；篩選無符合時說「沒有符合的物件」並可清除；「都沿用上一版」只在真的如此時才出現', async ({ page }) => {
  const fake = new FakeDistance()
  const objs = [zobj('v-a', 'part', '螺絲'), zobj('v-b', 'tool', '起子'), zobj('v-w', 'part', '線材', { carried: true, zone_id: 'z-pick' })]
  await openZoning(page, fake, () => objs)
  const tool = page.getByTestId('zoning-kind-tool')
  await expect(tool).toHaveAttribute('aria-pressed', 'true')
  await expect(tool).toHaveText('✓ 工具 (1)')
  await tool.click()
  await expect(tool).toHaveAttribute('aria-pressed', 'false')
  await expect(tool).toContainText('○')
  await expect(tool).toContainText('已隱藏')
  await tool.click()
  await expect(tool).toHaveText('✓ 工具 (1)')

  // 有新物件、但被搜尋篩掉：不能說「都沿用上一版」
  await page.getByTestId('zoning-search').fill('zzz')
  await expect(page.getByTestId('zoning-no-match')).toContainText('沒有符合的物件')
  await expect(page.getByTestId('zoning-no-new')).toHaveCount(0)
  await expect(page.getByTestId('zoning-empty')).toHaveCount(0)
  await page.getByTestId('zoning-clear-filter').click()
  await expect(page.getByTestId('zoning-search')).toHaveValue('')
  await expect(page.getByTestId('zoning-object')).toHaveCount(3)
  // 類別全關也一樣
  for (const k of ['part', 'tool', 'place', 'hand']) await page.getByTestId(`zoning-kind-${k}`).click()
  await expect(page.getByTestId('zoning-no-match')).toBeVisible()
  await page.getByTestId('zoning-clear-filter').click()
  await expect(page.getByTestId('zoning-object')).toHaveCount(3)
})

test('步驟 3：真的沒有新物件（全是上一版沿用）時才說「都沿用上一版」', async ({ page }) => {
  const fake = new FakeDistance()
  await openZoning(page, fake, () => [zobj('v-w', 'part', '線材', { carried: true, zone_id: 'z-pick' })])
  await expect(page.getByTestId('zoning-no-new')).toContainText('都沿用上一版')
})

test('步驟 3 沒有草稿：唯讀清單列出已寫入列的物件與所在區域；未指定標「未指定區域」且不勾完成', async ({ page }) => {
  const fake = new FakeDistance()
  fake.addVersion([{ code: 'Z-PICK-1', name: '料盒區', center: { x: 0, y: 40, z: 30 } }])
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('ws-step-3').click()
  const list = page.getByTestId('zoning-ws-objects')
  await expect(list).toContainText('這份工時表用到的物件與區域')
  await expect(list.getByTestId('zoning-ws-object')).toHaveCount(1)
  await expect(list.getByTestId('zoning-ws-object')).toContainText('螺絲')
  await expect(list.getByTestId('zoning-ws-object-zone')).toHaveText('未指定區域')
  await expect(page.getByTestId('ws-step-3-done')).toHaveCount(0)
})

test('步驟 3 沒有草稿：物件都已指定區域 → 清單顯示區域名稱，頁籤打勾', async ({ page }) => {
  const fake = new FakeDistance()
  fake.addVersion([{ code: 'Z-PICK-1', name: '料盒區', center: { x: 0, y: 40, z: 30 } }])
  fake.assignments[VOCAB] = 'lv-1-Z-PICK-1'
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('ws-step-3').click()
  await expect(page.getByTestId('zoning-ws-object-zone')).toHaveText('料盒區')
  await expect(page.getByTestId('ws-step-3-done')).toBeVisible()
})
