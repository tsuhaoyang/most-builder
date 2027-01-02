// ADR-046 UI e2e 共用：用 API 建工時表、開工序關係頁、拖線。
import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test'

export const AUTH = { 'X-Username': 'IEC141289' }
export const WS = '55555555-5555-5555-5555-555555555555'
const OBJ = '66666666-6666-6666-6666-666666666666'
const GM = { seq: 'GM', rule_set_code: 'MINIMOST_FACTORY_V1', a0: { reach_cm: 20 }, g2: { g_code: 'g_grasp' }, a3: { reach_cm: 25 }, p5: { p_base_code: 'p_place_none' } }

export async function seeded(request: APIRequestContext): Promise<boolean> {
  return (await request.get(`/api/v2/worksheets/${WS}`, { headers: AUTH })).status() === 200
}

/** 複製 demo 工時表後存 n 列。levels 省略＝每列都在第 1 排（舊的排換算出來沒有任何線）。wiGroups 依序給作業名稱。 */
export async function createSheet(
  request: APIRequestContext, n: number, opts: { levels?: string[]; wiGroups?: string[]; freqs?: number[] } = {},
): Promise<{ wsId: string; ids: string[] }> {
  const wsId = ((await (await request.post(`/api/v2/worksheets/${WS}/clone`, { headers: AUTH })).json()) as { new_worksheet_id: string }).new_worksheet_id
  const ids = Array.from({ length: n }, () => crypto.randomUUID())
  const rows = ids.map((id, k) => ({
    id, seq_no: k + 1, hand: 'RH', object_vocab_id: OBJ, frequency: opts.freqs?.[k] ?? 1, narrative: `動作${k + 1}`, cycle: GM,
    wi_group: opts.wiGroups?.[k] ?? `作業${Math.floor(k / 2) + 1}`,
    level: { ascription: 'main', level: opts.levels?.[k] ?? '1' },
  }))
  const saved = await request.put(`/api/v2/worksheets/${wsId}`, { headers: AUTH, data: { rows } })
  expect(saved.status(), await saved.text()).toBe(200)
  return { wsId, ids }
}

export interface Prec {
  mode: 'level' | 'explicit'
  edges: Array<{ wi_row_id: string; pred_wi_row_id: string }>
  groups: Array<{ key: string; members: string[] }>
  atomics: Array<{ key: string; group: string | null; members: string[] }>
  revision_no: number
}
export async function getPrec(request: APIRequestContext, wsId: string): Promise<Prec> {
  const r = await request.get(`/api/v2/worksheets/${wsId}/precedence`, { headers: AUTH })
  expect(r.status(), await r.text()).toBe(200)
  return (await r.json()) as Prec
}

/** 開「工序關係」頁（DEV 掛勾 __ddmTest；沒有就由呼叫端 skip）。 */
export async function openPrecedence(page: Page, wsId: string, nodes: number): Promise<boolean> {
  await page.goto('/')
  // 掛勾在 main.tsx 以動態 import 安裝，頁面 load 完的當下可能還沒好；登入檢查放行前 App 也還沒掛載，切頁事件會沒人接，所以一併等導覽列
  const hasHook = await page.waitForFunction(() => !!(window as unknown as Record<string, unknown>).__ddmTest && !!document.querySelector('nav'), undefined, { timeout: 5000 })
    .then(() => true, () => false)
  if (!hasHook) return false
  await page.evaluate((id) => {
    const t = (window as unknown as { __ddmTest: { workspace: { getState: () => { setActiveWs: (i: string) => void } } } }).__ddmTest
    t.workspace.getState().setActiveWs(id)
    window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'level' }))
  }, wsId)
  await expect(page.locator('[data-testid^="node-"]')).toHaveCount(nodes, { timeout: 15000 })
  // 節點由列直接畫出，模型（線、group）晚一點才載入；載入前的編輯會被載入蓋掉，所以等載入完成再操作
  await expect(page.locator('[data-testid="prec-page"][data-loaded="true"]')).toBeVisible({ timeout: 15000 })
  return true
}

export const nodeOf = (page: Page, id: string): Locator => page.getByTestId(`node-${id}`)
export const rowOf = (page: Page, id: string): Locator => page.getByTestId(`prec-row-${id}`)
export const edgeOf = (page: Page, pred: string, row: string): Locator => page.getByTestId(`edge-${pred}>${row}`)

async function center(l: Locator): Promise<{ x: number; y: number }> {
  const b = await l.boundingBox()
  if (!b) throw new Error('no bounding box')
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 }
}

/** 從 pred 右邊的綠點拖到 row 的方塊＝「pred 做完才能做 row」。 */
export async function drag(page: Page, pred: string, row: string): Promise<void> {
  const from = await center(page.getByTestId(`handle-${pred}`))
  const to = await center(nodeOf(page, row).locator('rect').first())
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 4 })
  await page.mouse.move(to.x, to.y, { steps: 4 })
  await page.mouse.up()
}

/** 勾選左欄的動作（點列）。 */
export async function tick(page: Page, ...ids: string[]): Promise<void> {
  for (const id of ids) await rowOf(page, id).click()
}

/** 核准（發布）這份工時表：之後是凍結版本。 */
export async function publish(request: APIRequestContext, wsId: string): Promise<void> {
  const r = await request.post(`/api/v2/worksheets/${wsId}/publish`, { headers: AUTH })
  expect(r.status(), await r.text()).toBe(200)
}
