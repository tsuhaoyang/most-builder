/**
 * 已寫入的列標／取消「此動作無距離」：真前端接真後端（ADR-040，2027-01-02 裁決）。
 * 每個案例照順序操作，中途套用、存檔、重新載入、另存新版，最後比對**整個 cycle**（不只距離）、畫面工時與後端總工時。
 *
 * 步驟：nd／man／off＝抽屜選「無距離」「手動」「未標示」；pnd／pman＝在距離表按；數字＝A0 腳步改成那麼多公分；f＝改次數為 3；
 *       |＝套用；=＝應該沒有東西可套用；S＝存檔；R＝重新載入；C＝另存新版後打開新版
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { openSection } from './sections'

const AUTH = { 'X-Username': 'IEC141289' }
const SEED = '55555555-5555-5555-5555-555555555555'
const CODE = 'MINIMOST_FACTORY_V2'
const why = { tmu: 9, reason: '測試用' }
const A = { a0: { reach_cm: 20, foot_cm: 30, twist_deg: 45 }, a6: { reach_cm: 10 }, b1: { b_code: 'b_bend' }, g2: { g_code: 'g_grasp' } }
const P = { a3: { reach_cm: 20 }, b4: { b_code: 'b_none' } }
const CYCLES: Record<string, Record<string, unknown>> = {
  'GM 簡單': { seq: 'GM', rule_set_code: CODE, ...A, ...P, p5: { p_base_code: 'p_place_single' } },
  'GM 有人工指定值': { seq: 'GM', rule_set_code: CODE, ...A, ...P, g2: { g_code: 'g_grasp', repeat_count: 2, manual_override: why },
    p5: { p_base_code: 'p_place_single', p_addon_codes: ['a_align', 'a_insert'], repeat_count: 2 } },
  'CM 一段 M': { seq: 'CM', rule_set_code: CODE, ...A, m3: { m_components: [{ verb_code: 'm_push', distance_cm: 30 }] }, x4: { x_code: 'x_none' }, i5: { i_code: 'i_none' } },
  'CM 兩段 M': { seq: 'CM', rule_set_code: CODE, ...A, b1: { b_code: 'b_bend', manual_override: why },
    m3: { m_components: [{ verb_code: 'm_push', distance_cm: 30 }, { verb_code: 'm_pull', distance_cm: 45 }], repeat_count: 2 },
    x4: { x_code: 'x_none' }, i5: { i_code: 'i_check', repeat_count: 2 } },
}
const MANUAL = 'manual'
/** [起始狀態, 步驟, 最後的 A0 腳步, 其他格的距離（原值或 0）, 最後的狀態] */
type Case = [string | null, string, number, '原值' | '0', string | null]
const CASES: Case[] = [
  [null, 'nd | S R', 0, '0', 'not_applicable'],
  [null, 'nd | S R off | S', 30, '原值', null],
  [null, '45 | nd | S R off | S', 45, '原值', null],  // 改過再標，同一次存檔
  [null, '45 nd | S R off | S', 45, '原值', null],
  [null, '45 | nd | man | S R off | S', 45, '原值', null],  // 標記→手動也在同一次存檔
  [null, 'nd man | S R = off man =', 0, '0', MANUAL],  // 沒套用又選回來＝沒動過
  [null, 'nd | S R off man | S', 30, '原值', MANUAL],  // 選過未標示（畫面已放回）再選手動：保留畫面上的
  [null, 'nd off = off nd man off = man | S', 30, '原值', MANUAL],
  [MANUAL, 'off man = nd | off | S', 30, '原值', null],
  [MANUAL, 'nd | S R off | nd | man | S R off | S', 30, '原值', null],
  [null, 'nd | man | 45 | nd | S R off | S', 45, '原值', null],  // 標記之後人又改：以最後填的為準
  [null, 'nd | man | 45 | 0 | S R off | S', 0, '原值', null],
  [null, 'nd | S C off | S', 30, '原值', null],
  [null, '45 | nd | S C f | S C off | S', 45, '原值', null],
  [null, 'pnd S R off | S', 30, '原值', null],
  [null, '45 | pnd pman S R off | S', 45, '原值', null],
  [null, 'pnd pman pnd S C off | S', 30, '原值', null],
  [MANUAL, '45 | pnd S R pman S off | S', 45, '原值', null],
]

type Cycle = Record<string, Record<string, unknown> | null>
const withDistances = (c: Cycle, a0Foot: number, rest: '原值' | '0') => {
  const out = structuredClone(c)
  for (const k of ['a0', 'a3', 'a6']) if (out[k] && rest === '0') Object.assign(out[k]!, { reach_cm: 0, foot_cm: 0 })
  Object.assign(out.a0!, { foot_cm: a0Foot })
  if (rest === '0' && out.m3) for (const m of out.m3.m_components as Array<Record<string, unknown>>) m.distance_cm = 0
  return out
}

async function readRow(request: APIRequestContext, ws: string) {
  const r = await request.get(`/api/v2/worksheets/${ws}`, { headers: AUTH })
  expect(r.status(), await r.text()).toBe(200)
  const sheet = await r.json()
  return { revision: sheet.revision_no as number, total: sheet.total_tmu as number, row: sheet.rows[0] as Record<string, unknown> & { cycle: { slot_inputs: Cycle } } }
}
/** 在自己的 SKU 下新建工時表：在 demo 的 SKU 下多一版，會讓同時跑的其他測試不是最新版而不能核准。 */
async function newSheet(request: APIRequestContext): Promise<string> {
  const get = async (url: string) => (await (await request.get(url, { headers: AUTH })).json()) as Array<{ id: string }>
  const post = async (url: string, data: object) => {
    const r = await request.post(url, { headers: AUTH, data })
    expect(r.status(), await r.text()).toBe(201)
    return r.json()
  }
  const [product] = await get('/api/v2/products')
  const sku = await post('/api/v2/skus', { product_id: product.id, sku_code: `zz-e2e-${crypto.randomUUID()}` })
  return (await post(`/api/v2/skus/${sku.id}/worksheets`, {})).worksheet_id
}
async function clone(request: APIRequestContext, ws: string): Promise<string> {
  const r = await request.post(`/api/v2/worksheets/${ws}/clone`, { headers: AUTH })
  expect(r.ok(), await r.text()).toBe(true)
  return (await r.json()).new_worksheet_id
}
const open = async (page: Page, ws: string) => {
  await page.goto(`/cases/${ws}/step/4`)
  await expect(page.getByTestId('work-row')).toHaveCount(1)
  await page.getByTestId('work-row').getByTestId('work-edit').click()
  await expect(page.getByTestId('row-drawer').getByTestId('drawer-distance')).toBeVisible()
}

for (const [name, cycle] of Object.entries(CYCLES)) for (const [start, steps, foot, rest, status] of CASES) {
  // 沒有特殊內容的兩種只跑代表性的幾個，其餘由有人工指定值、重複次數、兩段 M 的兩種涵蓋
  if (['GM 簡單', 'CM 一段 M'].includes(name) && !['45 | nd | S R off | S', 'nd man | S R = off man =', 'pnd S R off | S'].includes(steps)) continue
  test(`${name}｜${start ?? '未標示'}｜${steps}`, async ({ page, request }) => {
    const seeded = (await request.get(`/api/v2/worksheets/${SEED}`, { headers: AUTH })).status() === 200
    test.skip(!seeded, 'demo worksheet 未種')
    await page.setViewportSize({ width: 2200, height: 1100 })
    // 語言存在後端、所有測試共用同一個使用者；別的測試會切成英文，所以這裡固定中文（其他欄位照真的）
    await page.route('**/api/v2/me', async route => {
      const res = await route.fetch()
      await route.fulfill({ response: res, json: { ...await res.json(), locale: 'zh-TW' } })
    })
    const { row: seedRow } = await readRow(request, SEED)
    let ws = await newSheet(request)
    const r = await request.put(`/api/v2/worksheets/${ws}`, { headers: AUTH, data: { rows: [{ id: crypto.randomUUID(), seq_no: 1, hand: 'RH',
      object_vocab_id: seedRow.object_vocab_id, to_vocab_id: seedRow.to_vocab_id ?? seedRow.object_vocab_id, frequency: 1, distance_status: start, cycle }] } })
    expect(r.status(), await r.text()).toBe(200)
    const base = (await readRow(request, ws)).row.cycle.slot_inputs
    await open(page, ws)

    const drawer = page.getByTestId('row-drawer')
    const apply = drawer.getByTestId('drawer-apply')
    const panel = async (id: string) => {
      await openSection(page, 'distance')
      if (!(await page.getByTestId('distance-row').count())) await page.getByTestId('distance-toggle').click()
      await page.getByTestId(id).click()
      await expect(page.getByTestId('distance-mark-manual')).toBeEnabled()
    }
    let freq = 1
    for (const s of steps.split(' ')) {
      if (s === 'nd' || s === 'man' || s === 'off') await drawer.getByTestId('drawer-distance').selectOption({ nd: 'not_applicable', man: MANUAL, off: '' }[s]!)
      else if (s === 'pnd') { await panel('distance-mark-na'); await expect(page.getByTestId('distance-status')).toContainText('此動作無距離') }
      else if (s === 'pman') { await panel('distance-mark-manual'); await expect(page.getByTestId('distance-status')).toContainText('手動') }
      else if (s === '|') { await apply.click(); await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔'); await expect(apply).toBeDisabled() }
      else if (s === '=') await expect(apply).toBeDisabled()
      else if (s === 'f') { freq = 3; await drawer.getByTestId('summary-freq').fill('3') }
      else if (s === 'S') {
        const { revision } = await readRow(request, ws)
        await page.getByRole('button', { name: '儲存', exact: true }).click()
        await expect.poll(async () => (await readRow(request, ws)).revision).toBe(revision + 1)
      } else if (s === 'R') await open(page, ws)
      else if (s === 'C') { ws = await clone(request, ws); await open(page, ws) }
      else {
        await drawer.getByTestId('flow-item-A1').getByRole('button').first().click()
        const modal = page.locator('[data-slot-modal]')
        await modal.locator('select').nth(1).selectOption(s)
        await modal.getByRole('button', { name: '✕' }).click()
      }
    }
    const got = await readRow(request, ws)
    const want = withDistances(base, foot, rest)
    // 人把 A0 的腳步填成 0 時，A0 的伸手也是標記清掉後人看著的 0
    if (steps.includes(' 0 ')) Object.assign(want.a0!, { reach_cm: 0 })
    if (steps.includes('man | 45')) Object.assign(want.a0!, { reach_cm: 0 })
    expect(got.row.cycle.slot_inputs).toEqual(want)
    expect(got.row.distance_status).toBe(status)
    const calc = await (await request.post('/api/v2/minimost/calculate', { headers: AUTH, data: want })).json()
    expect(got.total).toBeCloseTo(calc.total_tmu * freq, 3)
    await expect(page.getByTestId('work-row')).toContainText(`${calc.total_tmu} TMU`)
  })
}
