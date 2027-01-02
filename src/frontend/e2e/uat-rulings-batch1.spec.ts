/**
 * Howard 2027-01-02 的五題裁決與同批修正（盲測查出、會漏資料或算錯工時的）。全部 /api/** 由 page.route 攔截，不寫 DB。
 * 後端那一半（核准真的擋、Excel 小計、次數 422）在 tests/integration/test_uat_rulings_batch1.py。
 */
import { test, expect, type Locator, type Page, type Route } from '@playwright/test'
import en from '../src/shared/i18n/resources/en'
import errorsZh from '../src/shared/i18n/resources/errors.zh-TW'
import zhTW from '../src/shared/i18n/resources/zh-TW'
import { frequencyOk, parseFrequency, subtotalTmu, sumTmu } from '../src/features/wi-workbench/frequency'
import { openSection } from './sections'

test.setTimeout(60_000)

const WS = '11111111-2222-3333-4444-555555555555'
const json = (route: Route, body: unknown, st = 200) => route.fulfill({ status: st, contentType: 'application/json', body: JSON.stringify(body) })
const OPTS = {
  code: 'MINIMOST_FACTORY_V2', multiplier: 1,
  a_bands: { reach: [{ max_value: 5, index: 1 }, { max_value: 30, index: 6 }], twist: [{ max_value: null, index: 0 }], foot: [{ max_value: null, index: 0 }] },
  b: [], g: [{ code: 'g_simple', label: '簡單抓握', modifier_key: null, requires_modifier: false }],
  p_bases: [{ code: 'p_put', label: '放置', label_en: 'Put' }], p_addons: [],
  m_verbs: [{ code: 'm_push', label: '推', pricing_kind: 'distance_ladder' }],
  x: [{ code: 'x_none', label: '無機器時間', mode: 'none' }], i: [{ code: 'i_none', label: '無', label_en: 'None' }],
}
const GM = { seq: 'GM', rule_set_code: 'MINIMOST_FACTORY_V2', a0: { reach_cm: 30 }, a3: { reach_cm: 5 }, a6: { reach_cm: 0 }, g2: { g_code: 'g_simple' } }

type Json = Record<string, unknown>
interface Api {
  rows: Json[]; drafts: Json[]; issues: Record<string, Json[]>
  report: Json | null; layout: boolean; objects: Json[]; publishError: Json | null
  /** 試算：回 null＝後端拒絕（422 M_DISTANCE_RANGE） */
  calc: (cycle: Json) => number | null
  published: number; confirmed: Json[]; saved: Json[]; patched: Json[]
}
const api = (over: Partial<Api> = {}): Api => ({ rows: [], drafts: [], issues: {}, report: { errors: [], warnings: [], rows: [], hints: [] }, layout: true, objects: [],
  publishError: null, calc: () => 10, published: 0, confirmed: [], saved: [], patched: [], ...over })

const row = (id: string, tmu: number, over: Json = {}): Json => ({
  wi_row_id: id, seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null, object_vocab_id: null, from_vocab_id: null, to_vocab_id: null,
  tool_vocab_id: null, component_vocab_id: null, frequency: 1, simo_group_id: null, wi_group: null, distance_status: 'manual', source_module_id: null, source_module_version: null,
  cycle: { seq_kind: 'GM', total_tmu: tmu, total_seconds: 0.36, narrative: `動作 ${id}`, narrative_en: null, slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] },
  level: null, lb_tags: null, ...over,
})
const draft = (id: string, over: Json = {}): Json => ({
  id, worksheet_id: WS, group_key: id, order_in_group: 0, sort_order: 1, source: 'manual', status: 'pending',
  content: { hand: 'RH', frequency: 1, cycle: GM, narrative: `草稿 ${id}` }, ai_candidates: null, ai_parse_run_id: null, import_row_id: null, source_revision: 1,
  created_by: 'x', created_at: '2027-01-02T00:00:00Z', updated_by: null, updated_at: '2027-01-02T00:00:00Z', confirmed_by: null, confirmed_at: null,
  committed_by: null, committed_at: null, committed_wi_row_id: null, source_rule_set_id: null, parse_snapshot: null, stale_reason: null, ...over,
})
const hint = (code: string, detail: Json): Json => ({ code, severity: 'hint', field: 'cycle', detail })
const COUNT = hint('object_count', { n: null, advice: 'confirm', reason: null, screw_fix: false, frequency: 1, repeat: 1, evidence: ['拿 3 個把手'] })

async function install(page: Page, a: Api) {
  const item = {
    process_version_id: 'pv', worksheet_id: WS, version_no: 'v1', status: 'draft', site_id: 's', site_name: 'Site', product_id: 'p1', product_name: 'P',
    sku_id: 'sk1', sku_name: 'S', process_name: '裁決工時表', total_tmu: 10, created_at: '2027-01-01T00:00:00Z', approved_at: null, model_label: null, version_count: 1,
    versions: [{ process_version_id: 'pv', worksheet_id: WS, version_no: 'v1', status: 'draft', total_tmu: 10, created_at: '2027-01-01T00:00:00Z', approved_at: null }],
  }
  const sheet = () => ({ worksheet_id: WS, status: 'draft', total_tmu: 0, rows: a.rows, default_rule_set: null, revision_no: 1 + a.saved.length, content_hash: null, distance_check_required: false })
  const ver = { id: 'lv1', sku_id: 'sk1', process_version_id: 'pv', version_no: 1, base_version_id: null, operator: null, zone_count: 0, scene_bytes: 0, created_by: 'x', created_at: '2027-01-01T00:00:00Z' }
  await page.route('/api/**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const method = req.method()
    const body = () => JSON.parse(req.postData() ?? '{}') as Json
    if (path === '/api/v2/me') return json(route, { employee_no: 'U1', roles: ['admin'], level: 3, locale: 'zh-TW' })
    if (path === '/api/v2/cases') return json(route, { total: 1, items: [item] })
    if (path === `/api/v2/worksheets/${WS}/publish`) {
      a.published += 1
      return a.publishError ? json(route, { error: { code: a.publishError.code, message: 'x', detail: a.publishError } }, 409) : json(route, { process_version_id: 'pv', status: 'approved' })
    }
    if (path === `/api/v2/worksheets/${WS}/level/validate`) return json(route, { valid: true, issues: [] })
    if (path === `/api/v2/worksheets/${WS}/export/lb-report`) return a.report ? json(route, a.report) : json(route, { error: { code: 'CONFLICT', message: 'x', detail: {} } }, 409)
    if (path === `/api/v2/worksheets/${WS}/versions`) return json(route, { status: 'draft', model_label: null, process_version_id: 'pv',
      versions: [{ worksheet_id: WS, version_no: 'v1', status: 'draft', model_label: null, is_current: true }] })
    if (path === `/api/v2/worksheets/${WS}/layout`) return json(route, { worksheet_id: WS, sku_id: 'sk1', latest_version_id: a.layout ? 'lv1' : null, is_latest: true, layout: a.layout ? { zones: [], version: ver } : null })
    if (path === `/api/v2/worksheets/${WS}/layouts`) return json(route, { sku_id: 'sk1', pinned_version_id: a.layout ? 'lv1' : null, latest_version_id: null, versions: [] })
    if (path === `/api/v2/worksheets/${WS}/objects`) return json(route, { worksheet_id: WS, objects: a.objects })
    if (path === `/api/v2/worksheets/${WS}/drafts`) return json(route, { worksheet_id: WS, items: a.drafts })
    if (path.startsWith('/api/v2/worksheet-drafts/') && method === 'PATCH') {
      const d = a.drafts.find(x => x.id === path.split('/').pop())!
      a.patched.push(body())
      d.content = body().content
      return json(route, d)
    }
    if (path === `/api/v2/worksheets/${WS}/work-rows/confirm`) { a.confirmed.push(body()); return json(route, { worksheet_id: WS, revision_no: 2, committed: a.drafts }) }
    if (path === `/api/v2/worksheets/${WS}/work-rows`) {
      const common = { narrative: null, narrative_en: null, hand: 'RH', wi_group: null, stages: {}, stale_reason: null, object_count_plan: null }
      const items = [
        ...a.rows.map((r, i) => ({ ...common, id: r.wi_row_id, kind: 'row', status: 'written', position: i + 1, total_tmu: (r.cycle as Json).total_tmu, frequency: r.frequency,
          distance_status: r.distance_status, source: null, issues: a.issues[r.wi_row_id as string] ?? [], source_text: r.source_text ?? null, source_group_key: r.source_group_key ?? null, source_row_no: null })),
        ...a.drafts.map((d, i) => ({ ...common, id: d.id, kind: 'draft', status: d.status, position: a.rows.length + i + 1, total_tmu: null, frequency: (d.content as Json).frequency,
          distance_status: null, source: 'manual', issues: a.issues[d.id as string] ?? [], source_text: null, source_group_key: null, source_row_no: null })),
      ]
      return json(route, { worksheet_id: WS, revision_no: 1, layout_version_id: 'lv1', items,
        summary: { total: items.length, written: a.rows.length, unconfirmed: a.drafts.length, pending: a.drafts.length, blocked_rows: 0, review_rows: 0, by_code: {} } })
    }
    if (path === `/api/v2/worksheets/${WS}` && method === 'PUT') { a.saved.push(body()); return json(route, sheet()) }
    if (path === `/api/v2/worksheets/${WS}`) return json(route, sheet())
    if (path === '/api/v2/minimost/calculate') {
      const tmu = a.calc(body())
      return tmu == null ? json(route, { error: { code: 'M_DISTANCE_RANGE', message: '[M_DISTANCE_RANGE] x', detail: { code: 'M_DISTANCE_RANGE' } } }, 422)
        : json(route, { seq: 'GM', total_tmu: tmu, total_seconds: 1, tech_line: 'A1 B0 G1' })
    }
    if (path === '/api/v2/rule-sets/active') return json(route, { id: 'rs-1', code: 'MINIMOST_FACTORY_V2', name_zh: 'v2' })
    if (path.startsWith('/api/v2/rule-sets/') && path.endsWith('/options')) return json(route, OPTS)
    if (path === '/api/v2/wi-ai/status') return json(route, { enabled: false, available: false })
    if (path === '/api/v2/audit-log') return json(route, { total: 0, items: [] })
    if (method === 'GET') return json(route, [])
    return json(route, { detail: `unexpected ${method} ${path}` }, 500)
  })
}

/** 記下所有確認框；`answer.ok` 決定按確定或取消。 */
function dialogs(page: Page, ok = false) {
  const seen: string[] = []
  const answer = { ok }
  page.on('dialog', d => { seen.push(d.message()); void (answer.ok ? d.accept() : d.dismiss()) })
  return { seen, answer }
}
const open = async (page: Page, a: Api, step: number) => { await install(page, a); await page.goto(`/cases/${WS}/step/${step}`) }
const drawerOf = (page: Page) => page.getByTestId('row-drawer')
async function openDrawer(page: Page, a: Api, edit: 'work-edit' | 'draft-edit'): Promise<Locator> {
  await open(page, a, 4)
  await page.getByTestId(edit).first().click()
  await expect(drawerOf(page).getByTestId('summary-base-tmu')).not.toHaveText('—')
  return drawerOf(page)
}
const nav = (page: Page, name: RegExp) => page.locator('nav').first().getByRole('button', { name })

// ── 裁決 1：核准 ─────────────────────────────────────────────

test('核准：工序關係有「要處理」、還有草稿沒寫入 → 再問一次；取消不送，確定才核准', async ({ page }) => {
  const err = (id: string) => ({ code: 'E_X', message: '有問題', wi_row_id: id, params: {} })
  const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')], report: { errors: [err('r1'), err('r2')], warnings: [], rows: [], hints: [] } })
  const d = dialogs(page)
  await open(page, a, 6)
  await page.getByTestId('step4-approve').click()
  await expect.poll(() => d.seen.length).toBe(1)
  expect(d.seen[0]).toContain('工序關係還有 2 項「要處理」')
  expect(d.seen[0]).toContain('編輯區還有 1 列沒寫入工時表')
  await expect(page.getByTestId('step4-approve')).toBeEnabled()
  expect(a.published).toBe(0)
  d.answer.ok = true
  await page.getByTestId('step4-approve').click()
  await expect.poll(() => a.published).toBe(1)
})

test('核准：都處理好了就不問；查不到工序關係的結果時要說，不當成沒問題', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)], report: null })
  const d = dialogs(page)
  await open(page, a, 6)
  await page.getByTestId('step4-approve').click()
  await expect.poll(() => d.seen.length).toBe(1)
  expect(d.seen[0]).toContain('查不到工序關係')
  a.report = { errors: [], warnings: [{ code: 'W_X', message: '提醒', wi_row_id: 'r1', params: {} }], rows: [], hints: [] }
  await expect(page.getByTestId('step4-approve')).toBeEnabled()
  await page.getByTestId('step4-approve').click()
  await expect.poll(() => a.published).toBe(1)
  expect(d.seen).toHaveLength(1)
})

for (const [name, over, text] of [
  ['沒有工作站設置', { layout: false }, '還沒有工作站設置'],
  ['物件沒歸區', { objects: [{ vocab_item_id: 'v1', name_zh: '料盒', name_en: null, kind: 'location', roles: ['from'], row_count: 1, zone_id: null },
    { vocab_item_id: 'v2', name_zh: '手', name_en: null, kind: 'hand', roles: ['to'], row_count: 1, zone_id: null }] }, '還有 1 個物件沒指定區域'],
] as const) {
  test(`核准：${name} → 只提醒，不擋也不再問`, async ({ page }) => {
    const a = api({ rows: [row('r1', 10)], ...(over as Partial<Api>) })
    const d = dialogs(page)
    await open(page, a, 6)
    await expect(page.getByTestId('approve-station-note')).toContainText(text)
    await page.getByTestId('step4-approve').click()
    await expect.poll(() => a.published).toBe(1)
    expect(d.seen).toEqual([])
  })
}

test('核准被擋：區域搬動後沒重算的列 → 說明是哪幾列，並帶到步驟 4', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)], publishError: { code: 'DISTANCE_OUTDATED', outdated_count: 1, rows: [{ wi_row_id: 'r2', seq_no: 2 }] } })
  await open(page, a, 6)
  await page.getByTestId('step4-approve').click()
  const err = page.getByTestId('approve-error')
  await expect(err).toContainText(errorsZh.DISTANCE_OUTDATED as string)
  await expect(err).toContainText('共 1 列要重算：#2')
  await page.getByTestId('approve-error-go').click()
  await expect(page.getByTestId('ws-step-4')).toHaveAttribute('aria-selected', 'true')
})

// ── 裁決 2、5：次數 ───────────────────────────────────────────

test('次數請確認：只請人確認，不給採用；確認全部前再問一次並列出是哪幾列', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)], drafts: [draft('d1'), draft('d2'), draft('d3')],
    issues: { d1: [COUNT], d3: [hint('repeat_suggestion', { n: 4, slot: 'x4', evidence: '鎖 4 顆' })] } })
  const d = dialogs(page)
  await open(page, a, 4)
  const first = page.getByTestId('draft-row').first()
  await expect(first.getByTestId('draft-object-count')).toContainText('句子寫「拿 3 個把手」，這一列目前「這一句做幾次」是 1')
  await expect(first.getByTestId('object-count-adopt')).toHaveCount(0)
  await expect(first.getByTestId('object-count-skip')).toBeVisible()
  await page.getByTestId('draft-confirm-all').click()
  await expect.poll(() => d.seen).toEqual([zhTW.workbench.workRows.countsConfirm.replace('{{count}}', '2').replace('{{list}}', '2、4')])
  expect(a.confirmed).toHaveLength(0)
  d.answer.ok = true
  await page.getByTestId('draft-confirm-all').click()
  await expect.poll(() => a.confirmed.length).toBe(1)
})

test('次數都確認過：確認全部不多問', async ({ page }) => {
  const a = api({ drafts: [draft('d1')], issues: { d1: [hint('multi_pickup', {})] } })
  const d = dialogs(page)
  await open(page, a, 4)
  await page.getByTestId('draft-confirm-all').click()
  await expect.poll(() => a.confirmed.length).toBe(1)
  expect(d.seen).toEqual([])
})

// ── 裁決 3、第 9 項：單次／次數／小計與合計 ──────────────────────

test('每列並列單次／次數／小計；句子的合計乘次數、不算 SIMO', async ({ page }) => {
  const one = { source_text: '鎖附外殼', source_group_key: 'g1' }
  const a = api({ rows: [row('r1', 61, { ...one, frequency: 4 }), row('r2', 59, one), row('r3', 1, { ...one, frequency: 7, simo_group_id: 'SIMO-1' })] })
  await open(page, a, 4)
  await expect(page.getByTestId('work-tmu')).toHaveText(['單次 61 TMU × 4 次＝小計 244 TMU', '單次 59 TMU × 1 次＝小計 59 TMU', '單次 1 TMU × 7 次＝小計 0 TMU（SIMO 不計）'])
  await expect(page.getByTestId('work-group-total')).toContainText('合計 303 TMU')
  await openSection(page, 'table')
  await expect(page.getByTestId('row-subtotal')).toHaveText(['244', '59', '0'])
  await page.screenshot({ path: test.info().outputPath('once-times-subtotal.png'), fullPage: true })
})

test('次數、小計、合計的規則', () => {
  expect(['1', '0.5', '10000', '1.234'].map(x => frequencyOk(parseFrequency(x)))).toEqual([true, true, true, true])
  expect(['', ' ', 'abc', '0', '-1', '10001', '1.2345', 'Infinity', '1e-10', '0.0004'].map(x => frequencyOk(parseFrequency(x)))).toEqual(Array(10).fill(false))
  expect([subtotalTmu(121, 2.5, null), subtotalTmu(10, 3, 'S'), subtotalTmu(10, 3, ' '), subtotalTmu(null, 3, null), subtotalTmu(10, 0, null)]).toEqual([302.5, 0, 30, null, null])
  expect([subtotalTmu(10, 20000, null), subtotalTmu(10, NaN, null), subtotalTmu(10, -1, null)], '超過上限的舊列照乘').toEqual([200000, null, null])
  expect([sumTmu([1, 2]), sumTmu([1, null]), sumTmu([])]).toEqual([3, null, 0])
})

// ── 裁決 4：距離格名稱 ─────────────────────────────────────────

test('距離格在編輯列叫取得／移動／返回，不用編號', async ({ page }) => {
  const drawer = await openDrawer(page, api({ drafts: [draft('d1')] }), 'draft-edit')
  await expect(drawer.getByTestId('slot-key')).toHaveText(['取得', 'B1', 'G', '移動', 'B2', 'P', '返回'])
  await drawer.getByTestId('flow-seq').selectOption('CM')
  await expect(drawer.getByTestId('slot-key')).toHaveText(['取得', 'B1', 'G', 'M', 'X', 'I', '返回'])
})

test('工時表畫面的文字（中英文）沒有距離格編號，三格名稱只有一組', () => {
  const texts = (o: unknown): string[] => (typeof o === 'string' ? [o] : Object.values(o as object).flatMap(texts))
  for (const r of [zhTW, en]) expect(texts(r.workbench).filter(x => /(^|[^\w{])(A[0-36]|M3)(?![\w×x])/.test(x))).toEqual([])
  for (const [r, get, move, back] of [[zhTW, '取得', '移動', '返回'], [en, 'Get', 'Move', 'Return']] as const) {
    const s = r.workbench.distance.slot
    expect([s.a0, s.a3, s.m3, s.a6]).toEqual([get, move, move, back])
    const like = (x: string, name: string) => expect(x.toLowerCase()).toContain(name.toLowerCase())
    const { caption, modalTitle } = r.workbench.slot
    for (const [xs, name] of [[[caption.aGrasp, modalTitle.a0, r.workbench.wiEditor.slotLabel.aGet], get], [[caption.aMove, modalTitle.a3, r.workbench.wiEditor.slotLabel.aPlace], move],
      [[caption.aReturn, modalTitle.a6, r.workbench.wiEditor.slotLabel.aReturn], back]] as const) xs.forEach(x => like(x, name))
  }
})

// ── 第 6、7 項：離開與確認全部 ──────────────────────────────────

const LEAVES: Record<string, (p: Page) => Promise<unknown>> = {
  側欄首頁: p => nav(p, /首頁/).click(),
  側欄工時表: p => nav(p, /工時表/).click(),
  返回清單: p => p.getByRole('button', { name: '← 返回工時表清單' }).click(),
  上一頁: p => p.goBack(),
}
for (const [name, leave] of Object.entries(LEAVES)) for (const kind of ['表上未存檔', '抽屜未套用'] as const) {
  test(`${name}離開工時表頁，${kind}：先問；取消留在原處、修改還在，確定才離開`, async ({ page }) => {
    const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')] })
    const d = dialogs(page)
    await install(page, a)
    await page.goto('/users')
    await page.evaluate(ws => { history.pushState(null, '', `/cases/${ws}/step/4`); dispatchEvent(new PopStateEvent('popstate')) }, WS)
    if (kind === '表上未存檔') {
      await openSection(page, 'table')
      await page.getByTestId('row-freq').fill('3')
      await expect(page.getByTestId('ws-unsaved')).toBeVisible()
    } else {
      await page.getByTestId('draft-edit').click()
      await drawerOf(page).getByTestId('summary-freq').fill('3')
      await expect(drawerOf(page).getByTestId('drawer-apply')).toBeEnabled()
    }
    await leave(page)
    await expect.poll(() => d.seen).toEqual([kind === '表上未存檔' ? zhTW.cases.page.unsavedConfirm : zhTW.workbench.drawer.discardConfirm])
    await expect.poll(() => new URL(page.url()).pathname).toBe(`/cases/${WS}/step/4`)
    await expect(kind === '表上未存檔' ? page.getByTestId('row-freq') : drawerOf(page).getByTestId('summary-freq')).toHaveValue('3')
    d.answer.ok = true
    await leave(page)
    await expect(page.getByTestId('case-context-bar')).toHaveCount(0)
    expect(d.seen).toHaveLength(2)
  })
}

test('沒有修改就直接離開，不問', async ({ page }) => {
  const d = dialogs(page)
  await openDrawer(page, api({ drafts: [draft('d1')] }), 'draft-edit')
  await nav(page, /首頁/).click()
  await expect(page.getByTestId('case-context-bar')).toHaveCount(0)
  expect(d.seen).toEqual([])
})

for (const edit of ['draft-edit', 'work-edit'] as const) {
  test(`抽屜（${edit === 'draft-edit' ? '草稿' : '已寫入的列'}）有沒套用的修改：確認全部先擋並說明是哪一列；關掉抽屜就能寫入`, async ({ page }) => {
    const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')] })
    const d = dialogs(page, true)
    const drawer = await openDrawer(page, a, edit)
    await drawer.getByTestId('summary-freq').fill('3')
    await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
    await page.getByTestId('draft-confirm-all').click()
    await expect(page.getByTestId('draft-msg')).toContainText(`第 ${edit === 'draft-edit' ? 2 : 1} 列在右側有還沒套用的修改`)
    expect([a.confirmed.length, d.seen.length]).toEqual([0, 0])
    await drawer.getByTestId('drawer-cancel').click()
    await page.getByTestId('draft-confirm-all').click()
    await expect.poll(() => a.confirmed.length).toBe(1)
  })
}

// ── 第 8 項：次數輸入 ──────────────────────────────────────────

for (const edit of ['draft-edit', 'work-edit'] as const) {
  test(`次數輸入（${edit === 'draft-edit' ? '草稿' : '已寫入的列'}抽屜）：負數、0、空白、太大都擋並說明，不自動改成 1；小數可以用`, async ({ page }) => {
    const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')] })
    const drawer = await openDrawer(page, a, edit)
    const input = drawer.getByTestId('summary-freq')
    for (const bad of ['-2', '0', '', '10001', '1.2345']) {
      await input.fill(bad)
      await expect(input).toHaveValue(bad)
      await expect(drawer.getByTestId('summary-freq-error')).toContainText('次數要大於 0')
      await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
    }
    await input.fill('1.5')
    await expect(drawer.getByTestId('summary-freq-error')).toHaveCount(0)
    await drawer.getByTestId('drawer-apply').click()
    if (edit === 'draft-edit') await expect.poll(() => (a.patched[0]?.content as Json | undefined)?.frequency).toBe(1.5)
    else await expect(page.getByTestId('work-tmu').first()).toHaveText('單次 10 TMU × 1.5 次＝小計 15 TMU')
  })
}

test('次數輸入（工時表）：不能用的次數儲存時擋下並說明第幾列；改好才送出', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)] })
  await open(page, a, 4)
  await openSection(page, 'table')
  const input = page.getByTestId('row-freq').nth(1)
  const save = page.getByRole('button', { name: '儲存', exact: true })
  await input.fill('-3')
  await expect(page.getByTestId('row-freq-error')).toBeVisible()
  await expect(page.getByTestId('row-subtotal').nth(1)).toHaveText('—')
  await expect(page.getByText(/合計 — TMU/)).toBeVisible()
  await save.click()
  await expect(page.getByText('第 2 列的次數不能用（要大於 0、不超過 10000，小數最多三位）')).toBeVisible()
  expect(a.saved).toHaveLength(0)
  await input.fill('2.5')
  await save.click()
  await expect.poll(() => a.saved.length).toBe(1)
  expect((a.saved[0].rows as Json[]).map(r => r.frequency)).toEqual([1, 2.5])
})

test('手動新增：次數不能用時「加入」停用', async ({ page }) => {
  await open(page, api(), 2)
  await expect(page.getByTestId('editor-add')).toBeEnabled()
  await page.getByTestId('summary-freq').fill('0')
  await expect(page.getByTestId('editor-add')).toBeDisabled()
})

// ── 第 10、11、12 項 ──────────────────────────────────────────

test('伸手距離填負數：說明不能填，改成正數就消失', async ({ page }) => {
  const drawer = await openDrawer(page, api({ drafts: [draft('d1')] }), 'draft-edit')
  await drawer.getByTestId('flow-item-A1').getByRole('button').first().click()
  await page.getByTestId('a-distance-cm-input').fill('-5')
  await expect(page.getByTestId('a-distance-negative')).toHaveText(zhTW.workbench.aDistance.negative)
  await page.getByTestId('a-distance-cm-input').fill('4')
  await expect(page.getByTestId('a-distance-negative')).toHaveCount(0)
})

test('草稿抽屜：試算失敗時說明原因（已翻譯），算得出來就消失', async ({ page }) => {
  const a = api({ drafts: [draft('d1')], calc: c => ((c.a0 as Json).reach_cm === 5 ? null : 10) })
  const drawer = await openDrawer(page, a, 'draft-edit')
  const pick = async (tmu: number) => {
    await drawer.getByTestId('flow-item-A1').getByRole('button').first().click()
    await page.getByTestId(`a-distance-row-${tmu}`).click()
    await page.locator('[data-slot-modal]').getByRole('button', { name: '✕' }).click()
  }
  await pick(1)
  await expect(drawer.getByTestId('drawer-calc-error')).toHaveText(zhTW.workbench.drawer.calcFailed.replace('{{reason}}', errorsZh.M_DISTANCE_RANGE as string))
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await pick(6)
  await expect(drawer.getByTestId('drawer-calc-error')).toHaveCount(0)
})

test('距離有值、只是狀態沒標：不寫「缺移動距離」', async ({ page }) => {
  const miss = (detail: Json): Json => ({ code: 'distance_missing', severity: 'block', field: 'distance_status', detail })
  const a = api({ rows: [row('r1', 10, { distance_status: null }), row('r2', 10, { distance_status: null })], issues: { r1: [miss({ reason: 'not_marked' })], r2: [miss({})] } })
  await open(page, a, 4)
  await expect(page.getByTestId('work-issue-distance_missing')).toHaveText(['距離狀態未標示', '缺移動距離'])
})

// ── 複查後補的 ─────────────────────────────────────────────

test('抽屜改到一半，從表上刪掉那一列：離開只問一次「有未存檔」，不再問抽屜', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)] })
  const d = dialogs(page, true)
  const drawer = await openDrawer(page, a, 'work-edit')
  await drawer.getByTestId('summary-freq').fill('3')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await openSection(page, 'table')
  await page.getByTestId('row-freq').first().locator('xpath=ancestor::tr').getByRole('button').last().click()
  await expect(page.getByTestId('row-freq')).toHaveCount(1)
  d.seen.length = 0
  await nav(page, /首頁/).click()
  await expect(page.getByTestId('case-context-bar')).toHaveCount(0)
  expect(d.seen).toEqual([zhTW.cases.page.unsavedConfirm])
})

test('抽屜正在改的草稿被刪掉：離開不問', async ({ page }) => {
  const a = api({ drafts: [draft('d1'), draft('d2')] })
  const d = dialogs(page, true)
  const drawer = await openDrawer(page, a, 'draft-edit')
  await drawer.getByTestId('summary-freq').fill('3')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  a.drafts = a.drafts.slice(1)  // 刪除成功後清單重讀
  await page.route('**/api/v2/worksheet-drafts/d1', r => (r.request().method() === 'DELETE' ? r.fulfill({ status: 204, body: '' }) : r.fallback()))
  await page.getByTestId('draft-row').first().getByRole('button', { name: '刪除' }).click()
  await expect(page.getByTestId('draft-row')).toHaveCount(1)
  await expect(drawerOf(page)).toHaveCount(0)
  d.seen.length = 0
  await nav(page, /首頁/).click()
  await expect(page.getByTestId('case-context-bar')).toHaveCount(0)
  expect(d.seen).toEqual([])
})

test('切到另一份還沒載入或找不到的工時表：離開不說「有未存檔」', async ({ page }) => {
  const d = dialogs(page)
  await open(page, api({ rows: [row('r1', 10)] }), 4)
  await openSection(page, 'table')
  await expect(page.getByTestId('row-freq')).toHaveCount(1)
  const OTHER = '99999999-0000-0000-0000-000000000000'
  let release = () => {}
  const held = new Promise<void>(r => { release = r })
  await page.route(`**/api/v2/worksheets/${OTHER}**`, async r => { await held; await json(r, { error: { code: 'NOT_FOUND', message: 'x', detail: {} } }, 404) })
  const go = (path: string) => page.evaluate(x => { history.pushState(null, '', x); dispatchEvent(new PopStateEvent('popstate')) }, path)
  await go(`/cases/${OTHER}/step/4`)
  await expect(page.getByTestId('row-freq')).toHaveCount(0)
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  await nav(page, /首頁/).click()
  await expect(page.getByTestId('case-context-bar')).toHaveCount(0)
  await go(`/cases/${OTHER}/step/4`)
  release()
  await expect(page.getByTestId('ws-not-found')).toBeVisible()
  await nav(page, /首頁/).click()
  await expect(page.getByTestId('ws-not-found')).toHaveCount(0)
  expect(d.seen).toEqual([])
})

test('抽屜有沒套用的修改：按「核准」先擋並說明是哪一列；關掉抽屜就能核准', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)] })
  await page.setViewportSize({ width: 1920, height: 1000 })  // 窄畫面時抽屜蓋住步驟 6 的分頁
  const d = dialogs(page, true)
  await open(page, a, 4)
  await page.getByTestId('work-edit').nth(1).click()
  const drawer = drawerOf(page)
  await drawer.getByTestId('summary-freq').fill('3')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await page.getByTestId('ws-step-6').click()
  await page.getByTestId('step4-approve').click()
  await expect(page.getByTestId('approve-drawer-pending')).toContainText('第 2 列在右側有還沒套用的修改')
  expect([a.published, d.seen.length]).toEqual([0, 0])
  await drawer.getByTestId('drawer-cancel').click()
  await expect(page.getByTestId('approve-drawer-pending')).toHaveCount(0)  // 不必再按一次核准
  await page.getByTestId('step4-approve').click()
  await expect.poll(() => a.published).toBe(1)
})

test('抽屜擋住核准的提示：在抽屜按「套用」後也會消失；再改到一半不會自己跳出來', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)] })
  await page.setViewportSize({ width: 1920, height: 1000 })
  await open(page, a, 4)
  await page.getByTestId('work-edit').nth(1).click()
  const drawer = drawerOf(page)
  await drawer.getByTestId('summary-freq').fill('3')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await page.getByTestId('ws-step-6').click()
  await page.getByTestId('step4-approve').click()
  await expect(page.getByTestId('approve-drawer-pending')).toBeVisible()
  await drawer.getByTestId('drawer-apply').click()
  await expect(page.getByTestId('approve-drawer-pending')).toHaveCount(0)
  await drawer.getByTestId('summary-freq').fill('4')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await expect(page.getByTestId('approve-drawer-pending')).toHaveCount(0)
})

test('抽屜並列單次／次數／小計；SIMO 的小計是 0；超過上限的舊列照乘', async ({ page }) => {
  const a = api({ rows: [row('r1', 10, { frequency: 3 }), row('r2', 10, { frequency: 3, simo_group_id: 'S' }), row('r3', 10, { frequency: 20000 })] })
  const drawer = await openDrawer(page, a, 'work-edit')
  await expect(drawer.getByTestId('summary-bar')).toContainText(/單次 TMU.*次數（這一句做幾次）.*小計 TMU/s)
  await expect(drawer.getByTestId('summary-subtotal')).toHaveText('30')
  await page.getByTestId('work-edit').nth(1).click()
  await expect(drawer.getByTestId('summary-subtotal')).toHaveText('0')
  await openSection(page, 'table')
  await expect(page.getByTestId('row-subtotal')).toHaveText(['30', '0', '200000'])
  await expect(page.getByText(/合計 200030 TMU/)).toBeVisible()
})

test('作業分組的合計：有次數不能用的列就顯示「—」', async ({ page }) => {
  await open(page, api({ rows: [row('r1', 10), row('r2', 10)] }), 4)
  await openSection(page, 'table')
  for (const i of [0, 1]) await page.getByTestId('row-freq').nth(i).locator('xpath=ancestor::tr').getByRole('checkbox').first().check()
  await page.getByPlaceholder(zhTW.workbench.wiEditor.wiNamePlaceholder).fill('上料')
  await page.getByRole('button', { name: zhTW.workbench.wiEditor.addToWi }).click()
  await openSection(page, 'outline')
  const outline = page.getByTestId('section-outline')
  await expect(outline).toContainText('20.0 TMU')
  await page.getByTestId('row-freq').first().fill('0')
  await expect(outline).toContainText('— TMU')
})

test('區域對不上的訊息：英文單數與複數、不把原因說死', async () => {
  expect(en.cases.detail.distanceOutdatedRows_one).toContain('{{count}} row needs')
  expect(errorsZh.DISTANCE_OUTDATED).toContain('例如')
  for (const r of [zhTW, en]) expect(`${r.cases.step4.noStation}${r.cases.step4.unzoned}`).not.toMatch(/仍可核准|can still approve/)
  for (const code of ['X_SECONDS_REQUIRED', 'A_NEGATIVE', 'A_RETURN_COMPONENT'] as const) expect(errorsZh[code]).toBeTruthy()
})

// ── PR #132 盲測後補的 ─────────────────────────────────────────

async function signedIn(page: Page) {
  const s = { out: 0 }
  const ME = { employee_no: 'E1001', roles: ['analyst'], display_name: null, session_login: true }
  await page.route('**/api/v2/auth/me', r => (s.out ? json(r, { error: { code: 'UNAUTHORIZED', message: 'x', detail: {} } }, 401) : json(r, ME)))
  await page.route('**/api/v2/auth/logout', r => { s.out++; return json(r, { ok: true }) })
  return s
}
const logoutButton = (page: Page) => page.locator('header').getByRole('button', { name: '登出' })

for (const where of ['工時表', '抽屜', '工序關係頁']) {
  test(`登出：${where}有未存檔的修改時先問；取消完全不送、還能存檔，確定才登出而且只問一次`, async ({ page }) => {
    const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')] })
    const types: string[] = []
    page.on('dialog', x => types.push(x.type()))
    const d = dialogs(page)
    await page.setViewportSize({ width: 1920, height: 1000 })
    await open(page, a, 4)
    const s = await signedIn(page)
    await page.reload()
    if (where === '抽屜') {
      await page.getByTestId('draft-edit').first().click()
      await drawerOf(page).getByTestId('summary-freq').fill('3')
      await expect(drawerOf(page).getByTestId('drawer-apply')).toBeEnabled()
    } else {
      await openSection(page, 'table')
      await page.getByTestId('row-freq').fill('3')
      if (where === '工序關係頁') await page.getByTestId('ws-step-5').click()
    }
    // 抽屜開著會蓋住右上角的按鈕，鍵盤仍按得到
    await logoutButton(page).press('Enter')
    await expect.poll(() => d.seen.length).toBe(1)
    expect([s.out, types]).toEqual([0, ['confirm']])
    await expect(page.getByTestId('login-page')).toHaveCount(0)
    await expect(page.getByTestId('case-context-bar')).toBeVisible()
    if (where === '工時表') {
      await expect(page.getByTestId('row-freq')).toHaveValue('3')
      await page.getByRole('button', { name: '儲存', exact: true }).click()
      await expect.poll(() => a.saved.length).toBe(1)
      expect((a.saved[0].rows as Json[])[0].frequency).toBe(3)
      await page.getByTestId('row-freq').fill('4')
    }
    d.answer.ok = true
    await logoutButton(page).press('Enter')
    await expect(page.getByTestId('login-page')).toBeVisible()
    expect([s.out, types]).toEqual([1, ['confirm', 'confirm']])
  })
}

test('登出：只有工序關係的線還沒存也先問，確定後瀏覽器不再問', async ({ page }) => {
  const types: string[] = []
  page.on('dialog', x => types.push(x.type()))
  const d = dialogs(page)
  await install(page, api({ rows: [row('r1', 10), row('r2', 10)] }))
  await page.route(`**/api/v2/worksheets/${WS}/precedence`, r => json(r, { mode: 'explicit', revision_no: 1, edges: [], groups: [], atomics: [] }))
  const s = await signedIn(page)
  await page.goto(`/cases/${WS}/step/5`)
  await expect(page.locator('[data-testid="prec-page"][data-loaded="true"]')).toBeVisible()
  for (const id of ['r1', 'r2']) await page.getByTestId(`prec-row-${id}`).click()
  await page.getByTestId('prec-mk-group').click()
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
  await logoutButton(page).click()
  await expect.poll(() => d.seen).toEqual([zhTW.cases.page.unsavedConfirm])
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
  expect(s.out).toBe(0)
  // 直接重新整理：瀏覽器照樣會問
  expect(await page.evaluate(() => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented })).toBe(true)
  d.answer.ok = true
  await logoutButton(page).click()
  await expect(page.getByTestId('login-page')).toBeVisible()
  expect([s.out, types]).toEqual([1, ['confirm', 'confirm']])
})

for (const how of ['後端回 500', '斷線']) {
  test(`登出失敗（${how}）：不重載、說明仍是登入、修改還在；再離開照樣會問，恢復後可以登出`, async ({ page }) => {
    const a = api({ rows: [row('r1', 10)] })
    const types: string[] = []
    page.on('dialog', x => types.push(x.type()))
    dialogs(page, true)
    await install(page, a)
    const s = await signedIn(page)
    let broken = true
    await page.route('**/api/v2/auth/logout', r => (!broken ? r.fallback() : how === '斷線' ? r.abort() : json(r, { error: { code: 'INTERNAL', message: 'x', detail: {} } }, 500)))
    await page.goto(`/cases/${WS}/step/4`)
    await openSection(page, 'table')
    await page.getByTestId('row-freq').fill('3')
    await page.evaluate(() => { sessionStorage.setItem('ddm.workspace.upload.w1', '{}'); (window as unknown as { kept: boolean }).kept = true })
    await logoutButton(page).click()
    await expect(page.getByTestId('logout-failed')).toContainText('登出失敗，仍是登入狀態，請再試一次')
    await expect(page.getByTestId('row-freq')).toHaveValue('3')
    expect(await page.evaluate(() => [(window as unknown as { kept?: boolean }).kept, sessionStorage.getItem('ddm.workspace.upload.w1')])).toEqual([true, '{}'])
    // 沒有殘留「已確認離開」：重新整理照樣會問
    expect(await page.evaluate(() => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented })).toBe(true)
    broken = false
    await logoutButton(page).click()
    await expect(page.getByTestId('login-page')).toBeVisible()
    expect([s.out, types]).toEqual([1, ['confirm', 'confirm']])
  })
}

test('登出回 401：其實已經登出，當作成功，回登入頁、不說登出失敗', async ({ page }) => {
  const types: string[] = []
  page.on('dialog', x => types.push(x.type()))
  dialogs(page, true)
  await install(page, api({ rows: [row('r1', 10)] }))
  const s = await signedIn(page)
  await page.route('**/api/v2/auth/logout', r => { s.out++; return json(r, { error: { code: 'UNAUTHORIZED', message: 'x', detail: {} } }, 401) })
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').fill('3')
  await page.evaluate(() => sessionStorage.setItem('ddm.workspace.upload.w1', '{}'))
  await logoutButton(page).click()
  await expect(page.getByTestId('login-page')).toBeVisible()
  await expect(page.getByTestId('logout-failed')).toHaveCount(0)
  expect(await page.evaluate(() => sessionStorage.getItem('ddm.workspace.upload.w1'))).toBeNull()
  expect([s.out, types]).toEqual([1, ['confirm']])
})

test('登出成功清掉上傳進度（其他暫存不動）；同一人再登入，工時表與上傳按鈕照常', async ({ page }) => {
  await install(page, api({ rows: [row('r1', 10)] }))
  const s = await signedIn(page)
  await page.route('**/api/v2/auth/login', r => { s.out = 0; return json(r, { employee_no: 'E1001', roles: ['analyst'], display_name: null, session_login: true }) })
  await page.goto(`/cases/${WS}/step/2`)
  await expect(page.getByTestId('case-context-bar')).toBeVisible()
  await page.evaluate(ws => { sessionStorage.setItem(`ddm.workspace.upload.${ws}`, JSON.stringify({ importId: 'i', jobId: 'j', total: 3 })); sessionStorage.setItem('ddm.workspace.upload.other', '{}'); sessionStorage.setItem('keep', '1') }, WS)
  await logoutButton(page).click()
  const login = page.getByTestId('login-page')
  await expect(login).toBeVisible()
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter(k => k.startsWith('ddm.workspace.upload.') || k === 'keep'))).toEqual(['keep'])
  await login.getByLabel('員工編號').fill('E1001')
  await login.getByRole('button', { name: '登入' }).click()
  await expect(login).toBeHidden()
  await expect(page.getByTestId('case-context-bar')).toBeVisible()
  await page.getByTestId('input-mode-upload').click()
  await expect(page.getByTestId('upload-open')).toBeEnabled()
})

test('登出：沒有未存檔的修改就不問', async ({ page }) => {
  const d = dialogs(page)
  const s = await (async () => { await install(page, api({ rows: [row('r1', 10)] })); return signedIn(page) })()
  await page.goto(`/cases/${WS}/step/4`)
  await expect(page.getByTestId('case-context-bar')).toBeVisible()
  await logoutButton(page).click()
  await expect(page.getByTestId('login-page')).toBeVisible()
  expect([s.out, d.seen]).toEqual([1, []])
})

test('次數請確認：同一個動作有好幾列時說出幾列、合計幾次', async ({ page }) => {
  const a = api({ drafts: [draft('d1'), draft('d2'), draft('d3')],
    issues: { d1: [hint('object_count', { n: null, advice: 'confirm', reason: null, screw_fix: false, frequency: 1, repeat: 1, evidence: ['按壓按鈕 2 次'], rows: 3, total: 3 })] } })
  await open(page, a, 4)
  await expect(page.getByTestId('draft-row').first().getByTestId('draft-object-count')).toContainText('句子寫「按壓按鈕 2 次」，同一個動作有 3 列、次數合計 3。')
  // 多的列可能是真的動作：不可以叫人刪列
  await expect(page.getByTestId('draft-row').first().getByTestId('draft-object-count')).not.toContainText('刪')
})

test('手動輸入底部的「本列」TMU 與秒數和小計相同（含次數，SIMO 為 0）', async ({ page }) => {
  await open(page, api(), 2)
  await page.getByTestId('input-mode-manual').click()
  const editor = page.getByTestId('manual-editor')
  await expect(editor.getByTestId('summary-base-tmu')).toHaveText('10')
  await editor.getByTestId('summary-freq').fill('3')
  await expect(editor.getByTestId('summary-subtotal')).toHaveText('30')
  await expect(editor.getByTestId('summary-ct')).toHaveText('1.080')
  await expect(editor.getByTestId('editor-row-tmu')).toHaveText('本列 30 TMU ≈ 1.08 秒')
  await editor.getByPlaceholder(zhTW.workbench.wiEditor.simoPlaceholder).fill('S')
  await expect(editor.getByTestId('editor-row-tmu')).toHaveText('本列 0 TMU ≈ 0.00 秒')
  await expect(editor.getByTestId('summary-ct')).toHaveText('0.000')
})

test('工時表的 CT(秒) 和小計一致：乘次數、SIMO 為 0，加起來等於合計', async ({ page }) => {
  await open(page, api({ rows: [row('r1', 100, { frequency: 2 }), row('r2', 185, { simo_group_id: 'S' }), row('r3', 50)] }), 4)
  await openSection(page, 'table')
  await expect(page.getByTestId('row-subtotal')).toHaveText(['200', '0', '50'])
  await expect(page.getByTestId('row-ct')).toHaveText(['7.20', '0.00', '1.80'])
})

// ── 存檔期間的修改不可遺失（PR #132 的 CI 查出）：寫入並讀回前鎖住 ─────────────

/** 扣住第一個符合的請求（先照常處理，回應等 `release`），之後的放行。 */
async function hold(page: Page, url: string, method: string) {
  let release = () => {}
  const gate = new Promise<void>(r => { release = r })
  const s = { hits: 0, release: () => release() }
  await page.route(url, async r => {
    if (r.request().method() !== method || s.hits++) return r.fallback()
    await gate
    return r.fallback()
  })
  return s
}
const SHEET = `**/api/v2/worksheets/${WS}`
const saveButton = (page: Page) => page.getByRole('button', { name: '儲存', exact: true })

test('存檔期間鎖住到讀回新內容為止；之後改的算未存檔，下一次用新版號存得進去', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)] })
  const d = dialogs(page)
  await open(page, a, 4)
  await openSection(page, 'table')
  const freq = page.getByTestId('row-freq')
  await freq.fill('3')
  const put = await hold(page, SHEET, 'PUT')
  await saveButton(page).click()
  await expect.poll(() => put.hits).toBe(1)
  await expect(page.getByTestId('ws-writing')).toHaveText(zhTW.cases.page.writing)
  await expect(freq).toBeDisabled()
  expect(await page.getByTestId('ws-body').evaluate(e => (e as HTMLElement).inert)).toBe(true)  // 拖曳與不是按鈕的區塊也擋
  await page.getByTestId('ws-step-3').click()  // 步驟分頁不鎖；切走再回來仍是鎖住
  await page.getByTestId('ws-step-4').click()
  await expect(freq).toBeDisabled()
  a.rows = [row('r1', 10, { frequency: 3 })]
  const reread = await hold(page, SHEET, 'GET')
  put.release()
  await expect.poll(() => reread.hits).toBe(1)
  await expect(freq).toBeDisabled()  // 存好了但還沒讀回：仍鎖
  reread.release()
  await expect(page.getByTestId('ws-writing')).toHaveCount(0)
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  await expect(freq).toHaveValue('3')
  await freq.fill('4')
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  await nav(page, /首頁/).click()
  await expect.poll(() => d.seen).toEqual([zhTW.cases.page.unsavedConfirm])
  await expect(freq).toHaveValue('4')
  await saveButton(page).click()
  await expect.poll(() => a.saved.length).toBe(2)
  expect(a.saved.map(b => [b.base_revision, (b.rows as Json[])[0].frequency])).toEqual([[1, 3], [2, 4]])
})

test('存檔失敗：解鎖，改的內容還在而且仍是未存檔', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)] })
  await open(page, a, 4)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').fill('3')
  await page.route(SHEET, r => r.request().method() === 'PUT' ? json(r, { error: { code: 'X', message: 'x', detail: {} } }, 500) : r.fallback())
  await saveButton(page).click()
  await expect(page.getByText(/儲存失敗/)).toBeVisible()
  await expect(page.getByTestId('row-freq')).toBeEnabled()
  await expect(page.getByTestId('row-freq')).toHaveValue('3')
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
})

test('全部確認並寫入的期間也鎖住，已寫入的列不會在這時被改', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')] })
  await open(page, a, 4)
  await openSection(page, 'table')
  const post = await hold(page, `${SHEET}/work-rows/confirm`, 'POST')
  await page.getByTestId('draft-confirm-all').click()
  await expect.poll(() => post.hits).toBe(1)
  await expect(page.getByTestId('row-freq')).toBeDisabled()
  post.release()
  await expect(page.getByTestId('row-freq')).toBeEnabled()
})

test('工序關係存檔期間鎖住（含鍵盤復原）；表與線一起存時兩次版號接得上', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)] })
  await install(page, a)
  const puts: Json[] = []
  let prec: Json = { mode: 'explicit', revision_no: 1, edges: [], groups: [], atomics: [] }
  // 工時表與工序關係共用同一個版號
  const rev = () => 1 + a.saved.length + puts.length
  await page.route(SHEET, async r => {
    if (r.request().method() === 'PUT') a.saved.push(r.request().postDataJSON() as Json)
    return json(r, { worksheet_id: WS, status: 'draft', total_tmu: 0, rows: a.rows, default_rule_set: null, revision_no: rev(), content_hash: null, distance_check_required: false })
  })
  await page.route(`${SHEET}/precedence`, r => {
    if (r.request().method() === 'PUT') { const b = r.request().postDataJSON() as Json; puts.push(b); prec = { ...prec, edges: b.edges, groups: b.groups, atomics: b.atomics } }
    return json(r, { ...prec, revision_no: rev() })
  })
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').first().fill('2')
  await page.getByTestId('ws-step-5').click()
  await expect(page.locator('[data-testid="prec-page"][data-loaded="true"]')).toBeVisible()
  for (const id of ['r1', 'r2']) await page.getByTestId(`prec-row-${id}`).click()
  await page.getByTestId('prec-mk-group').click()
  const put = await hold(page, `${SHEET}/precedence`, 'PUT')
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => put.hits).toBe(1)
  await expect(page.getByTestId('prec-undo')).toBeDisabled()
  await expect(page.getByTestId('jobs-save')).toHaveText(zhTW.levelSystem.prec.saving)
  await page.keyboard.press('Control+z')
  put.release()
  await expect(page.getByTestId('ws-writing')).toHaveCount(0)
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  expect([a.saved[0].base_revision, puts[0].expected_revision_no, (puts[0].groups as Json[]).length]).toEqual([1, 2, 1])
  // 之後的修改算未存檔，版號接著用
  await page.getByTestId('prec-row-r1').click()
  await page.getByTestId('prec-rm-group').click()
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => puts.length).toBe(2)
  expect([puts[1].expected_revision_no, a.saved.length]).toEqual([3, 1])
})

/** 有版號的假後端：版號不符回 409；工時表與工序關係共用版號。`fail`＝讀工時表失敗，`offline`＝全部斷線。 */
async function versioned(page: Page, a: Api) {
  await install(page, a)
  const s = { rev: 1, rows: 0, puts: [] as Json[], precPuts: [] as Json[], fail: false, offline: false, prec: { mode: 'explicit', edges: [], groups: [], atomics: [] } as Json }
  const conflict = (r: Route) => json(r, { error: { code: 'WORKSHEET_REVISION_CONFLICT', message: 'x', detail: { code: 'WORKSHEET_REVISION_CONFLICT' } } }, 409)
  const sheet = () => ({ worksheet_id: WS, status: 'draft', total_tmu: 0, rows: a.rows, default_rule_set: null, revision_no: s.rev, content_hash: null, distance_check_required: false })
  await page.route(SHEET, r => {
    if (s.offline) return r.abort('internetdisconnected')
    if (r.request().method() === 'GET') return s.fail ? json(r, { error: { code: 'X', message: 'x', detail: {} } }, 500) : json(r, sheet())
    const b = r.request().postDataJSON() as Json
    s.puts.push(b)
    if (b.base_revision !== s.rev) return conflict(r)
    s.rev += 1
    a.rows = (b.rows as Json[]).map(x => row(x.id as string, 10, { frequency: x.frequency }))
    return json(r, sheet())
  })
  await page.route(`${SHEET}/precedence`, r => {
    if (s.offline) return r.abort('internetdisconnected')
    if (r.request().method() === 'PUT') {
      const b = r.request().postDataJSON() as Json
      s.precPuts.push(b)
      if (b.expected_revision_no !== s.rev) return conflict(r)
      s.rev += 1
      s.prec = { ...s.prec, edges: b.edges, groups: b.groups, atomics: b.atomics }
    }
    return json(r, { ...s.prec, revision_no: s.rev })
  })
  await page.route(`${SHEET}/work-rows/confirm`, r => {
    s.rev += 1
    const committed = a.drafts
    a.rows = [...a.rows, ...committed.map(d => row(`w-${d.id as string}`, 10))]
    a.drafts = []
    return json(r, { worksheet_id: WS, revision_no: s.rev, committed })
  })
  return s
}
const go = (page: Page, path: string) => page.evaluate(x => { history.pushState(null, '', x); dispatchEvent(new PopStateEvent('popstate')) }, path)
const precLoaded = (page: Page) => expect(page.locator('[data-testid="prec-page"][data-loaded="true"]')).toBeVisible()
async function group(page: Page, ...ids: string[]) {
  for (const id of ids) await page.getByTestId(`prec-row-${id}`).click()
  await page.getByTestId('prec-mk-group').click()
}

test('存檔衝突（步驟 4）：修改留著、再存仍是衝突；按「重新載入」先確認，才換成伺服器的內容', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)] })
  const s = await versioned(page, a)
  const d = dialogs(page)
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  const freq = page.getByTestId('row-freq')
  await freq.fill('3')
  s.rev = 5
  a.rows = [row('r1', 10, { frequency: 7 })]
  await saveButton(page).click()
  await expect.poll(() => s.puts.length).toBe(1)
  await page.waitForTimeout(500)
  await expect(freq).toHaveValue('3')
  await saveButton(page).click()
  await expect.poll(() => s.puts.map(b => b.base_revision)).toEqual([1, 1])
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  const notice = page.getByTestId('ws-sync-notice')
  await expect(notice).toContainText('沒有存檔')
  await expect(page.getByTestId('ws-reload')).toHaveText('重新載入（放棄我的修改）')
  await page.getByTestId('ws-reload').click()
  await expect.poll(() => d.seen).toEqual([zhTW.workbench.sync.reloadConfirm])
  await expect(freq).toHaveValue('3')
  // 讀不到就不放棄修改
  d.answer.ok = true
  s.fail = true
  await page.getByTestId('ws-reload').click()
  await expect(notice).toContainText('重新載入失敗')
  await expect(freq).toHaveValue('3')
  s.fail = false
  await page.getByTestId('ws-reload').click()
  await expect(freq).toHaveValue('7')
  await expect(notice).toHaveCount(0)
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  await freq.fill('8')
  await saveButton(page).click()
  await expect.poll(() => s.rev).toBe(6)
  await expect(freq).toHaveValue('8')
})

test('存檔衝突（步驟 5）：表與線的修改都留著；重新載入後換成伺服器的內容', async ({ page }) => {
  const a = api({ rows: [row('r1', 10), row('r2', 10)] })
  const s = await versioned(page, a)
  dialogs(page, true)
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').first().fill('3')
  await page.getByTestId('ws-step-5').click()
  await precLoaded(page)
  await group(page, 'r1', 'r2')
  s.rev = 5
  a.rows = [row('r1', 10, { frequency: 7 }), row('r2', 10)]
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => s.puts.length).toBe(1)
  await page.waitForTimeout(500)
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('row-freq').first()).toHaveValue('3')
  await page.getByTestId('ws-step-5').click()
  await expect(page.getByTestId('ws-sync-notice')).toHaveAttribute('data-kind', 'conflict')
  await page.getByTestId('ws-reload').click()
  await expect(page.getByTestId('ws-sync-notice')).toHaveCount(0)
  await precLoaded(page)
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('row-freq').first()).toHaveValue('7')
  await page.getByTestId('ws-step-5').click()
  await group(page, 'r1', 'r2')
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => s.precPuts.map(b => b.expected_revision_no)).toEqual([5])
})

test('只有線的存檔衝突（步驟 5）：線留著、顯示衝突', async ({ page }) => {
  const s = await versioned(page, api({ rows: [row('r1', 10), row('r2', 10)] }))
  await page.goto(`/cases/${WS}/step/5`)
  await precLoaded(page)
  await group(page, 'r1', 'r2')
  s.rev = 5
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-save-error')).toContainText('沒有存檔')
  await expect(page.getByTestId('ws-sync-notice')).toHaveAttribute('data-kind', 'conflict')
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
})

test('全部確認成功但讀回失敗：說明畫面沒更新；之後存檔不會刪掉剛寫入的列', async ({ page }) => {
  const a = api({ rows: [row('r1', 10)], drafts: [draft('d1')] })
  const s = await versioned(page, a)
  dialogs(page, true)
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await expect(page.getByTestId('row-freq')).toHaveCount(1)
  s.fail = true
  await page.getByTestId('draft-confirm-all').click()
  await expect.poll(() => s.rev).toBe(2)
  await expect(page.getByTestId('row-freq')).toBeEnabled()
  await page.waitForTimeout(1500)
  await page.getByTestId('row-freq').fill('3')
  await saveButton(page).click()
  await expect.poll(() => s.puts.map(b => b.base_revision)).toEqual([1])  // 舊版號 → 409，不會蓋掉
  expect(a.rows.length).toBe(2)
  s.fail = false
  await page.getByTestId('ws-reload').click()
  await expect(page.getByTestId('row-freq')).toHaveCount(2)
  await expect(page.getByTestId('ws-sync-notice')).toHaveCount(0)
})

test('寫入後讀回失敗的說明：全部確認、存檔都不可只顯示成功；讀回後消失', async ({ page }) => {
  const s = await versioned(page, api({ rows: [row('r1', 10)], drafts: [draft('d1')] }))
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await expect(page.getByTestId('row-freq')).toHaveCount(1)
  s.fail = true
  await page.getByTestId('draft-confirm-all').click()
  const notice = page.getByTestId('ws-sync-notice')
  await expect(notice).toHaveText(`${zhTW.workbench.sync.stale}${zhTW.workbench.sync.reload}`)
  s.fail = false
  await page.getByTestId('ws-reload').click()  // 沒有修改：不必確認
  await expect(page.getByTestId('row-freq')).toHaveCount(2)
  await expect(notice).toHaveCount(0)
  await page.getByTestId('row-freq').first().fill('3')
  s.fail = true
  await saveButton(page).click()
  await expect(notice).toHaveAttribute('data-kind', 'stale')
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  await expect(page.getByTestId('row-freq').first()).toBeEnabled()
})

test('全部確認途中換到另一份工時表：另一份不鎖，存檔用自己的版號', async ({ page }) => {
  await versioned(page, api({ rows: [row('r1', 10)], drafts: [draft('d1')] }))
  const OTHER = '99999999-2222-3333-4444-555555555555'
  const puts: Json[] = []
  await page.route(`**/api/v2/worksheets/${OTHER}`, r => {
    if (r.request().method() === 'PUT') puts.push(r.request().postDataJSON() as Json)
    return json(r, { worksheet_id: OTHER, status: 'draft', total_tmu: 0, rows: [row('o1', 10)], default_rule_set: null, revision_no: 7 + puts.length, content_hash: null, distance_check_required: false })
  })
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await expect(page.getByTestId('row-freq')).toHaveCount(1)
  const post = await hold(page, `${SHEET}/work-rows/confirm`, 'POST')
  await page.getByTestId('draft-confirm-all').click()
  await expect.poll(() => post.hits).toBe(1)
  await go(page, `/cases/${OTHER}/step/4`)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').fill('3')
  const done = page.waitForResponse('**/work-rows/confirm')
  post.release()
  await done
  await page.waitForTimeout(300)
  await saveButton(page).click()
  await expect.poll(() => puts.map(b => b.base_revision)).toEqual([7])
  await expect(page.getByTestId('ws-sync-notice')).toHaveCount(0)
})

test('離線按「儲存」：說明連不上、解鎖、修改還在；恢復後不會自己送出，再按才存', async ({ page, context }) => {
  const s = await versioned(page, api({ rows: [row('r1', 10), row('r2', 10)] }))
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  const freq = page.getByTestId('row-freq').first()
  await freq.fill('3')
  s.offline = true
  await context.setOffline(true)
  await saveButton(page).click()
  await expect(page.getByText(/儲存失敗：連不上伺服器/)).toBeVisible()
  await expect(freq).toBeEnabled()
  await expect(freq).toHaveValue('3')
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  s.offline = false
  await context.setOffline(false)
  await page.waitForTimeout(500)
  expect(s.puts.length).toBe(0)
  await saveButton(page).click()
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
  expect(s.puts.length).toBe(1)
})

test('工序關係存檔途中離開再回來：剛存的 group 還在，再存一次不會清掉', async ({ page }) => {
  const s = await versioned(page, api({ rows: ['r1', 'r2', 'r3', 'r4'].map(x => row(x, 10)) }))
  dialogs(page, true)
  await page.goto(`/cases/${WS}/step/5`)
  await precLoaded(page)
  await group(page, 'r1', 'r2')
  const put = await hold(page, `${SHEET}/precedence`, 'PUT')
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => put.hits).toBe(1)
  await nav(page, /首頁/).click()
  await expect(page.getByTestId('case-context-bar')).toHaveCount(0)
  await go(page, `/cases/${WS}/step/5`)
  await precLoaded(page)
  put.release()
  await expect.poll(() => s.rev).toBe(2)
  await page.waitForTimeout(800)
  await group(page, 'r3', 'r4')
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => s.precPuts.length).toBe(2)
  expect((s.precPuts[1].groups as Json[]).length).toBe(2)
  expect(s.precPuts[1].expected_revision_no).toBe(2)
})

test('存檔等太久沒有回應：解鎖、修改還在，說明可能已存；後來真的存好了就消失', async ({ page }) => {
  await page.clock.install()
  const s = await versioned(page, api({ rows: [row('r1', 10)] }))
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').fill('3')
  const put = await hold(page, SHEET, 'PUT')
  await saveButton(page).click()
  await expect.poll(() => put.hits).toBe(1)
  await expect(page.getByTestId('row-freq')).toBeDisabled()
  await page.clock.runFor(61_000)
  await expect(page.getByTestId('ws-sync-notice')).toContainText('可能已經寫入')
  await expect(page.getByTestId('row-freq')).toBeEnabled()
  await expect(page.getByTestId('row-freq')).toHaveValue('3')
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  put.release()
  await expect.poll(() => s.rev).toBe(2)
  await expect(page.getByTestId('ws-sync-notice')).toHaveCount(0)
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
})

test('只有工序關係沒存時，步驟 4 的說明與「確認全部」都指到步驟 5', async ({ page }) => {
  await versioned(page, api({ rows: [row('r1', 10), row('r2', 10)], drafts: [draft('d1')] }))
  await page.goto(`/cases/${WS}/step/5`)
  await precLoaded(page)
  await group(page, 'r1', 'r2')
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('ws-guide')).toContainText(zhTW.cases.guide.s4UnsavedLevel)
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByText(zhTW.workbench.drafts.saveFirstLevel)).toBeVisible()
})

test('次數請確認：數量說的是另一個物件時用中性的說法，不顯示合計', async ({ page }) => {
  const a = api({ drafts: [draft('d1'), draft('d2')],
    issues: { d1: [hint('object_count', { n: null, advice: 'confirm', reason: null, screw_fix: false, frequency: 1, repeat: 1, evidence: ['再擦拭主板 3 次'], rows: 2, total: 2, other_object: true })] } })
  await open(page, a, 4)
  const said = page.getByTestId('draft-row').first().getByTestId('draft-object-count')
  await expect(said).toContainText('句子寫「再擦拭主板 3 次」。如果這一列不是這個動作，按「略過」；是的話，請確認次數。')
  await expect(said).not.toContainText('合計')
})

test('步驟 5 先存表再存線：存表途中換到另一份，不會把另一份的線寫進這一份', async ({ page }) => {
  const s = await versioned(page, api({ rows: [row('r1', 10), row('r2', 10)] }))
  dialogs(page, true)
  const OTHER = '99999999-2222-3333-4444-555555555555'
  await page.route(`**/api/v2/worksheets/${OTHER}`, r => json(r, { worksheet_id: OTHER, status: 'draft', total_tmu: 0, rows: [row('o1', 10)], default_rule_set: null, revision_no: 2, content_hash: null, distance_check_required: false }))
  await page.route(`**/api/v2/worksheets/${OTHER}/precedence`, r => json(r, { mode: 'level', edges: [], groups: [], atomics: [], revision_no: 2 }))
  await page.goto(`/cases/${WS}/step/4`)
  await openSection(page, 'table')
  await page.getByTestId('row-freq').first().fill('3')
  await page.getByTestId('ws-step-5').click()
  await precLoaded(page)
  const put = await hold(page, SHEET, 'PUT')
  await page.getByTestId('jobs-save').click()
  await expect.poll(() => put.hits).toBe(1)
  await go(page, `/cases/${OTHER}/step/5`)
  await precLoaded(page)
  put.release()
  await expect.poll(() => s.rev).toBeGreaterThan(1)
  await page.waitForTimeout(800)
  expect(s.precPuts).toEqual([])
})
