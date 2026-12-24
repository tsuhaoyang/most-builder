/**
 * DoD-1（ADR-035 D10 §0.4/§8.3；ADR-044）：黃金複本經 API 建 24 列 → 存 → lb-csv（20 欄，一個 motion 一列）
 * 與 expected 除 duration/action/source_wi_row_id 外逐欄相等；tasks_out==24；errors==[]。
 * 複本 TMU 與敘事和黃金不同，故排除 duration、action。
 */
import { test, expect, type APIRequestContext } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { ensureReplicaVocab, buildGoldenRows } from './support/goldenReplica'
import { openPrecedence } from './support/precedence'

const AUTH = { 'X-Username': 'IEC141289' }
const WS = '55555555-5555-5555-5555-555555555555'
const HERE = path.dirname(fileURLToPath(import.meta.url))
const EXPECTED = path.resolve(HERE, '..', '..', '..', 'docs', 'lb-integration', 'fixtures', 'server_node_tasks.expected.csv')

function parseCsv(text: string): { header: string[]; rows: string[][] } {
  const lines = text.replace(/^\ufeff/, '').trim().split('\n')
  const parse = (line: string): string[] => {
    const out: string[] = []
    let cur = '', q = false
    for (const ch of line) {
      if (ch === '"') q = !q
      else if (ch === ',' && !q) { out.push(cur); cur = '' }
      else cur += ch
    }
    out.push(cur)
    return out
  }
  return { header: parse(lines[0]), rows: lines.slice(1).map(parse) }
}

async function seeded(request: APIRequestContext): Promise<boolean> {
  return (await request.get(`/api/v2/worksheets/${WS}`, { headers: AUTH })).status() === 200
}

test('DoD-1: golden replica lb-csv equals expected except duration/action/source_wi_row_id', async ({ request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const vocab = await ensureReplicaVocab(request)
  const rows = buildGoldenRows(vocab)
  const wsId = ((await (await request.post(`/api/v2/worksheets/${WS}/clone`, { headers: AUTH })).json()) as { new_worksheet_id: string }).new_worksheet_id
  const saved = await request.put(`/api/v2/worksheets/${wsId}`, { headers: AUTH, data: { rows } })
  expect(saved.status(), await saved.text()).toBe(200)

  // errors==[] + tasks_out==24（ADR-044：24 個 motion 各 1 列）
  const rep = await (await request.get(`/api/v2/worksheets/${wsId}/export/lb-report`, { headers: AUTH })).json() as { errors: unknown[]; tasks_out: number }
  expect(rep.errors, JSON.stringify(rep.errors)).toEqual([])
  expect(rep.tasks_out).toBe(24)

  // lb-csv 除 duration/action/source_wi_row_id 外逐欄相等
  const csvText = await (await request.get(`/api/v2/worksheets/${wsId}/export/lb-csv`, { headers: AUTH })).text()
  const got = parseCsv(csvText)
  const exp = parseCsv(readFileSync(EXPECTED, 'utf-8'))
  expect(got.header).toHaveLength(20)
  expect(got.header).toEqual(exp.header)
  expect(got.rows.length).toBe(exp.rows.length)
  // 排除欄：duration（複本 TMU 不同，§8.3）、action（複本的 MOST 敘事不同）、
  // source_wi_row_id（複本 UUID 不同）。其餘語意欄（predecessors/group/atomic_group/quantity/qty_scope/
  // segment/fixed_station/offline_flag/role_type/general_role/part_id…）逐欄相等。
  // General 列（ADR-044 追記）：action 雖排除逐字比對，仍要帶角色前綴（LB 靠 action 文字分類）
  const roleCol = exp.header.indexOf('general_role'), actionCol = exp.header.indexOf('action')
  const gen = got.rows.filter(r => r[roleCol] === 'take_unit')
  expect(gen).toHaveLength(1)
  expect(gen[0][actionCol].startsWith('Take the unit from the cart: ')).toBe(true)
  const EXCLUDE = new Set(['duration', 'action', 'source_wi_row_id'])
  for (let r = 0; r < exp.rows.length; r++) {
    for (let c = 0; c < exp.header.length; c++) {
      if (EXCLUDE.has(exp.header[c])) continue
      expect(got.rows[r][c], `row ${r + 1} col ${exp.header[c]}`).toBe(exp.rows[r][c])
    }
  }
})

// 固定 fixture wi_row_id：seq_no n → 00000000-0000-4000-8000-<n 補零 12 位>
const fixtureId = (seqNo: number): string => `00000000-0000-4000-8000-${String(seqNo).padStart(12, '0')}`

test('DoD-1 via UI: 開工序關係頁（舊的排換算）→ 儲存改用新方式 → pill-ok → lb-csv equals expected (source_wi_row_id mapped, not excluded)', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const vocab = await ensureReplicaVocab(request)
  const rows = buildGoldenRows(vocab)
  // 複本 row id → fixture id（seq_no i+1）
  const idMap = new Map<string, string>()
  rows.forEach((r, i) => idMap.set(String((r as { id: string }).id), fixtureId(i + 1)))

  const wsId = ((await (await request.post(`/api/v2/worksheets/${WS}/clone`, { headers: AUTH })).json()) as { new_worksheet_id: string }).new_worksheet_id
  const saved = await request.put(`/api/v2/worksheets/${wsId}`, { headers: AUTH, data: { rows } })
  expect(saved.status(), await saved.text()).toBe(200)

  // 開工序關係頁：黃金複本還是舊的排（level 模式），畫面顯示換算出的線與說明
  test.skip(!(await openPrecedence(page, wsId, 24)), '需 dev server 暴露 __ddmTest')
  await expect(page.getByTestId('prec-level-note')).toBeVisible()
  expect(await page.locator('[data-testid^="edge-"]').count()).toBeGreaterThan(10)
  await expect(page.getByTestId('pill-ok')).toBeVisible({ timeout: 10000 })
  // 黃金複本有一組「同一個人」（J1–J3）都沒有 cub（只在 sub 裡）：舊的排允許，新方式要求 atomic 在 group 內，
  // 所以畫面自動替它們建一個新 group 並提醒使用者確認（與轉換腳本同一套；成員分散在不同 group 的才會拆掉）
  await expect(page.getByTestId('prec-auto-groups')).toContainText('1 組')
  await expect(page.getByTestId('prec-dropped')).toHaveCount(0)

  // 點「儲存」＝改用新方式（PUT precedence）；等存檔完成
  const [putResp] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith(`/worksheets/${wsId}/precedence`) && r.request().method() === 'PUT', { timeout: 10000 }),
    page.getByTestId('jobs-save').click(),
  ])
  expect(putResp.status(), await putResp.text()).toBe(200)
  await expect(page.getByTestId('prec-level-note')).toHaveCount(0)
  await expect(page.getByTestId('pill-ok')).toBeVisible({ timeout: 10000 })

  // GET lb-csv（存檔後的權威投影）
  const csvText = await (await request.get(`/api/v2/worksheets/${wsId}/export/lb-csv`, { headers: AUTH })).text()
  const got = parseCsv(csvText)
  const exp = parseCsv(readFileSync(EXPECTED, 'utf-8'))
  expect(got.header).toHaveLength(20)
  expect(got.header).toEqual(exp.header)
  expect(got.rows.length).toBe(exp.rows.length)

  const srcCol = exp.header.indexOf('source_wi_row_id')
  // 把複本 CSV 的 source_wi_row_id 換成 fixture id 後，source_wi_row_id 也納入比對（不排除）。
  // atomic_group：上面說的那組被拆掉，其餘欄位（含 predecessors、group）仍逐欄相等
  // group：J1–J3 原本只有 wcub、沒有 cub；畫面替它們自動建了一個 group（與轉換腳本同一套），所以這三列的 group 欄
  // 預期是空、實際是同一個新編號（其餘列的 group 仍逐欄相等）
  const EXCLUDE = new Set(['duration', 'action', 'atomic_group'])
  const grpCol = exp.header.indexOf('group')
  const atomCol = exp.header.indexOf('atomic_group')
  const autoRows = exp.rows.map((row, r) => (row[grpCol] === '' && got.rows[r][atomCol] !== '' ? r : -1)).filter(r => r >= 0)
  expect(autoRows.length, '自動建 group 的列（J1–J3）').toBe(3)
  expect(new Set(autoRows.map(r => got.rows[r][grpCol])).size).toBe(1)
  expect(got.rows[autoRows[0]][grpCol]).not.toBe('')
  for (let r = 0; r < exp.rows.length; r++) {
    for (let c = 0; c < exp.header.length; c++) {
      if (EXCLUDE.has(exp.header[c])) continue
      if (c === grpCol && autoRows.includes(r)) continue
      let gotVal = got.rows[r][c]
      if (c === srcCol) gotVal = idMap.get(gotVal) ?? gotVal   // 複本 id → fixture id
      expect(gotVal, `row ${r + 1} col ${exp.header[c]}`).toBe(exp.rows[r][c])
    }
  }
})
