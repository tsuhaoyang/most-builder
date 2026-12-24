/**
 * ADR-046 工序關係頁 UI：建 group／atomic group、跨 group atomic 被擋、拖線、環被擋、刪線、復原、
 * 儲存後線還在、匯出 CSV predecessors＝拉的線（經 Kahn 重編號對應）、舊的排換算、凍結版本唯讀、後端錯誤。
 * 需 dev server（__ddmTest, import.meta.env.DEV）＋真後端；沒有 hook 就 skip。
 */
import { test, expect } from '@playwright/test'
import { AUTH, createSheet, drag, edgeOf, getPrec, nodeOf, openPrecedence, publish, rowOf, seeded, tick } from './support/precedence'

test.afterEach(async ({ request }) => {
  const res = await request.patch('/api/v2/me/locale', { headers: AUTH, data: { locale: 'zh-TW' } })
  expect(res.ok(), `locale 還原失敗：${res.status()}`).toBeTruthy()
})

test('建 group：勾選 → 方塊出現、左欄 G 標籤、統計更新、可復原', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 4)
  test.skip(!(await openPrecedence(page, wsId, 4)), '需 dev server 暴露 __ddmTest')

  await expect(page.getByTestId('prec-help-line')).toContainText('做完才能做')
  await tick(page, ids[0], ids[1])
  await page.getByTestId('prec-mk-group').click()
  await expect(page.getByTestId('group-cub1')).toBeVisible()
  await expect(rowOf(page, ids[0]).getByTestId('tag-g')).toHaveText('G1')
  await expect(rowOf(page, ids[1]).getByTestId('tag-g')).toHaveText('G1')
  await expect(rowOf(page, ids[2]).getByTestId('tag-g')).toHaveCount(0)
  await expect(page.getByTestId('prec-stats')).toContainText('group 1 個')
  await expect(page.getByTestId('prec-dirty')).toBeVisible()

  // 復原（Ctrl+Z）：group 消失、不再有未存修改
  await page.getByTestId('prec-svg').click({ position: { x: 5, y: 5 } })
  await page.keyboard.press('Control+z')
  await expect(page.getByTestId('group-cub1')).toHaveCount(0)
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)

  // 沒勾就按：提示
  await page.getByTestId('prec-mk-group').click()
  await expect(page.getByTestId('prec-toast')).toContainText('先在左邊勾選動作')
})

test('建 atomic group：group 內勾 2 個以上；移出 group 會一併移出 atomic；Shift 連選', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 4)
  test.skip(!(await openPrecedence(page, wsId, 4)), '需 dev server 暴露 __ddmTest')

  // Shift 連選：第 1 個點一下、Shift 點第 3 個 → 三個都勾
  await rowOf(page, ids[0]).click()
  await rowOf(page, ids[2]).click({ modifiers: ['Shift'] })
  await expect(page.getByText('已勾選 3 個動作')).toBeVisible()
  await page.getByTestId('prec-mk-group').click()
  await tick(page, ids[0], ids[1])
  await page.getByTestId('prec-mk-atomic').click()
  await expect(page.getByTestId('atomic-wcub1')).toBeVisible()
  await expect(rowOf(page, ids[0]).getByTestId('tag-a')).toHaveText('A1')
  await expect(rowOf(page, ids[2]).getByTestId('tag-a')).toHaveCount(0)

  // 移出 group：G、A 標籤都沒了
  await tick(page, ids[0])
  await page.getByTestId('prec-rm-group').click()
  await expect(rowOf(page, ids[0]).getByTestId('tag-g')).toHaveCount(0)
  await expect(rowOf(page, ids[0]).getByTestId('tag-a')).toHaveCount(0)
  // 只移出 atomic：G 還在
  await tick(page, ids[1])
  await page.getByTestId('prec-rm-atomic').click()
  await expect(rowOf(page, ids[1]).getByTestId('tag-g')).toHaveText('G1')
  await expect(rowOf(page, ids[1]).getByTestId('tag-a')).toHaveCount(0)
})

test('跨 group 的 atomic 被擋；沒有 group 的也被擋；只勾 1 個也被擋', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 4)
  test.skip(!(await openPrecedence(page, wsId, 4)), '需 dev server 暴露 __ddmTest')

  await tick(page, ids[0], ids[1]); await page.getByTestId('prec-mk-group').click()
  await tick(page, ids[2], ids[3]); await page.getByTestId('prec-mk-group').click()
  await expect(page.getByTestId('group-cub2')).toBeVisible()

  await tick(page, ids[1], ids[2]); await page.getByTestId('prec-mk-atomic').click()
  await expect(page.getByTestId('prec-toast')).toContainText('同一個 group')
  await expect(page.locator('[data-testid^="atomic-"]')).toHaveCount(0)

  await page.getByRole('button', { name: '清除勾選' }).click()
  await tick(page, ids[0]); await page.getByTestId('prec-mk-atomic').click()
  await expect(page.getByTestId('prec-toast')).toContainText('至少要勾 2 個')
})

test('拖線建立、環被擋、右欄勾選清單灰掉會成環的並說明、點線 Delete 刪除', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 4)
  test.skip(!(await openPrecedence(page, wsId, 4)), '需 dev server 暴露 __ddmTest')

  await drag(page, ids[0], ids[1])
  await expect(edgeOf(page, ids[0], ids[1])).toHaveCount(1)
  await drag(page, ids[1], ids[2])
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(2)
  await expect(page.getByTestId('prec-stats')).toContainText('線 2 條')
  await expect(page.getByTestId('prec-stats')).toContainText('沒有任何線的動作 1 個')

  // 環：#3 → #1 會繞回來，被擋
  await drag(page, ids[2], ids[0])
  await expect(page.getByTestId('prec-toast')).toContainText('互相等待')
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(2)
  // 重複的線：提示已有
  await drag(page, ids[0], ids[1])
  await expect(page.getByTestId('prec-toast')).toContainText('已經有了')

  // 選 #1：右欄「要先做完」清單裡，等 #1 的 #2、#3 會成環 → 灰掉並說明；#4 可選
  await nodeOf(page, ids[0]).locator('rect').first().click()
  await expect(page.getByTestId('prec-node-panel')).toBeVisible()
  await expect(page.getByTestId(`pred-${ids[1]}`).locator('input')).toBeDisabled()
  await expect(page.getByTestId(`pred-why-${ids[2]}`)).toContainText('不能反過來')
  await expect(page.getByTestId(`pred-${ids[3]}`).locator('input')).toBeEnabled()
  // 用勾選建線：#4 要先做完 → #1
  await page.getByTestId(`pred-${ids[3]}`).locator('input').check()
  await expect(edgeOf(page, ids[3], ids[0])).toHaveCount(1)
  // 「做完後才能做」顯示後面的動作（#1 → #2）
  await expect(page.getByTestId('panel-succs')).toContainText('#2')

  // 點線、Delete 刪除
  await edgeOf(page, ids[0], ids[1]).dispatchEvent('click')
  await expect(page.getByTestId('prec-edge-panel')).toBeVisible()
  await page.keyboard.press('Delete')
  await expect(edgeOf(page, ids[0], ids[1])).toHaveCount(0)
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(2)

  // 右欄按鈕刪除
  await edgeOf(page, ids[1], ids[2]).dispatchEvent('click')
  await page.getByTestId('prec-edge-delete').click()
  await expect(edgeOf(page, ids[1], ids[2])).toHaveCount(0)
})

test('儲存後線、group、atomic 都在；重新載入還在；匯出 CSV 的 predecessors 等於拉的線', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 4)
  test.skip(!(await openPrecedence(page, wsId, 4)), '需 dev server 暴露 __ddmTest')

  await tick(page, ids[0], ids[1]); await page.getByTestId('prec-mk-group').click()
  await tick(page, ids[0], ids[1]); await page.getByTestId('prec-mk-atomic').click()
  // 拉線：#1→#2（同 group 內）、#2→#3、#4→#3（#4 排在 #3 前面做；列序不等於先後）
  await drag(page, ids[0], ids[1])
  await drag(page, ids[1], ids[2])
  await drag(page, ids[3], ids[2])
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(3)

  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)
  await expect(page.getByTestId('prec-save-error')).toHaveCount(0)

  const p = await getPrec(request, wsId)
  expect(p.mode).toBe('explicit')
  expect(new Set(p.edges.map(e => `${e.pred_wi_row_id}>${e.wi_row_id}`))).toEqual(new Set([`${ids[0]}>${ids[1]}`, `${ids[1]}>${ids[2]}`, `${ids[3]}>${ids[2]}`]))
  expect(p.groups).toEqual([{ key: 'cub1', members: [ids[0], ids[1]] }])
  expect(p.atomics).toEqual([{ key: 'wcub1', group: 'cub1', members: [ids[0], ids[1]], mixed_groups: false }])

  // 重新載入：線還在
  expect(await openPrecedence(page, wsId, 4)).toBe(true)
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(3)
  await expect(page.getByTestId('prec-level-note')).toHaveCount(0)
  await expect(rowOf(page, ids[0]).getByTestId('tag-a')).toHaveText('A1')

  // 匯出 CSV：task_id 是 Kahn 重編號，用 source_wi_row_id 對回動作；predecessors 必須剛好是拉的線
  const csv = await (await request.get(`/api/v2/worksheets/${wsId}/export/lb-csv`, { headers: AUTH })).text()
  const lines = csv.replace(/^\ufeff/, '').trim().split('\n')
  const parse = (line: string): string[] => {
    const out: string[] = []; let cur = ''; let q = false
    for (const ch of line) { if (ch === '"') q = !q; else if (ch === ',' && !q) { out.push(cur); cur = '' } else cur += ch }
    out.push(cur); return out
  }
  const head = parse(lines[0])
  const col = (n: string) => head.indexOf(n)
  const recs = lines.slice(1).map(parse)
  const taskOf = new Map(recs.map(r => [r[col('source_wi_row_id')], r[col('task_id')]]))
  const got = new Set<string>()
  for (const r of recs) {
    const row = r[col('source_wi_row_id')]
    for (const pr of r[col('predecessors')].split(/[,;\s]+/).filter(Boolean)) {
      const pred = [...taskOf].find(([, tid]) => tid === pr)?.[0]
      got.add(`${pred}>${row}`)
    }
  }
  expect(got).toEqual(new Set([`${ids[0]}>${ids[1]}`, `${ids[1]}>${ids[2]}`, `${ids[3]}>${ids[2]}`]))
  // 先做的任務編號比較小（Kahn）
  for (const r of recs) for (const pr of r[col('predecessors')].split(/[,;\s]+/).filter(Boolean)) expect(Number(pr)).toBeLessThan(Number(r[col('task_id')]))
  // group／atomic group 欄：#1、#2 同站同人
  const rec = (id: string) => recs.find(r => r[col('source_wi_row_id')] === id)!
  expect(rec(ids[0])[col('group')]).not.toBe('')
  expect(rec(ids[0])[col('group')]).toBe(rec(ids[1])[col('group')])
  expect(rec(ids[0])[col('atomic_group')]).not.toBe('')
  expect(rec(ids[2])[col('atomic_group')]).toBe('')
})

test('舊的排換算：顯示換算出的線與說明；儲存後改用新方式', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3, { levels: ['1', '2', '3'] })
  expect((await getPrec(request, wsId)).mode).toBe('level')
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  await expect(page.getByTestId('prec-level-note')).toContainText('從舊的排換算出來')
  await expect(edgeOf(page, ids[0], ids[1])).toHaveCount(1)
  await expect(edgeOf(page, ids[1], ids[2])).toHaveCount(1)
  // 還沒改任何東西：不算未存修改
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)

  await edgeOf(page, ids[1], ids[2]).dispatchEvent('click')
  await page.getByTestId('prec-edge-delete').click()
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-level-note')).toHaveCount(0)
  const p = await getPrec(request, wsId)
  expect(p.mode).toBe('explicit')
  expect(p.edges).toEqual([{ wi_row_id: ids[1], pred_wi_row_id: ids[0] }])
})

test('動作設定（離線）隨「儲存」存進工時表，不影響線', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  await drag(page, ids[0], ids[1])
  await nodeOf(page, ids[2]).locator('rect').first().click()
  await page.getByTestId('attr-offline').check()
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)  // 表（動作設定）與線都存完了
  await expect(page.getByTestId('prec-save-error')).toHaveCount(0)
  await expect.poll(async () => {
    const w = await (await request.get(`/api/v2/worksheets/${wsId}`, { headers: AUTH })).json() as { rows: Array<{ wi_row_id: string; lb_tags: { offline: boolean } }> }
    return w.rows.find(r => r.wi_row_id === ids[2])?.lb_tags.offline
  }).toBe(true)
  expect((await getPrec(request, wsId)).edges).toHaveLength(1)
})

test('凍結版本唯讀：看得到線，沒有綠點與建立／移出按鈕；後端也擋（409）', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3, { levels: ['1', '2', '3'] })
  await publish(request, wsId)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  await expect(page.getByTestId('prec-readonly')).toBeVisible()
  await expect(edgeOf(page, ids[0], ids[1])).toHaveCount(1)
  await expect(page.locator('[data-handle]')).toHaveCount(0)
  for (const t of ['prec-mk-group', 'prec-mk-atomic', 'prec-rm-group', 'prec-rm-atomic', 'jobs-save', 'prec-undo', 'prec-tidy']) {
    await expect(page.getByTestId(t)).toHaveCount(0)
  }
  // 可以看：選動作看得到右欄，但勾選清單全 disabled、沒有動作設定可改
  await nodeOf(page, ids[1]).locator('rect').first().click()
  await expect(page.getByTestId(`pred-${ids[0]}`).locator('input')).toBeDisabled()
  await expect(page.getByTestId('attr-offline')).toBeDisabled()
  // 凍結版本不能被改（後端 409，同整份存檔）
  const p = await getPrec(request, wsId)
  const res = await request.put(`/api/v2/worksheets/${wsId}/precedence`, { headers: AUTH, data: { expected_revision_no: p.revision_no, edges: [], groups: [], atomics: [] } })
  expect(res.status()).toBe(409)
})

test('後端 422 PRECEDENCE_CYCLE：顯示訊息並用紅框標出環上的動作', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')
  await page.route(`**/api/v2/worksheets/${wsId}/precedence`, async route => {
    if (route.request().method() !== 'PUT') return route.continue()
    await route.fulfill({
      status: 422, contentType: 'application/json',
      json: { error: { code: 'PRECEDENCE_CYCLE', message: 'cycle', detail: { code: 'PRECEDENCE_CYCLE', wi_row_ids: [ids[0], ids[1]] } } },
    })
  })
  await drag(page, ids[0], ids[2])
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-save-error')).toContainText('互相等待')
  await expect(nodeOf(page, ids[0]).locator('rect').first()).toHaveAttribute('stroke', '#dc2626')
  await expect(nodeOf(page, ids[1]).locator('rect').first()).toHaveAttribute('stroke', '#dc2626')
  await expect(nodeOf(page, ids[2]).locator('rect').first()).not.toHaveAttribute('stroke', '#dc2626')
  // 修改後紅框清掉
  await edgeOf(page, ids[0], ids[2]).dispatchEvent('click')
  await page.getByTestId('prec-edge-delete').click()
  await expect(nodeOf(page, ids[0]).locator('rect').first()).not.toHaveAttribute('stroke', '#dc2626')
})

test('後端 409 版本衝突：顯示訊息，未存修改保留', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')
  await page.route(`**/api/v2/worksheets/${wsId}/precedence`, async route => {
    if (route.request().method() !== 'PUT') return route.continue()
    await route.fulfill({ status: 409, contentType: 'application/json', json: { error: { code: 'WORKSHEET_REVISION_CONFLICT', message: 'conflict', detail: {} } } })
  })
  await drag(page, ids[0], ids[1])
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-save-error')).toBeVisible()
  await expect(page.getByTestId('prec-dirty')).toBeVisible()
  await expect(edgeOf(page, ids[0], ids[1])).toHaveCount(1)
})

test('畫面位置：拖完會存，重新載入位置不變；重新排整齊可復原', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  const box = async () => (await nodeOf(page, ids[0]).locator('rect').first().boundingBox())!
  const before = await box()
  const title = nodeOf(page, ids[0]).locator('rect').first()
  const c = { x: before.x + before.width / 2, y: before.y + before.height / 2 }
  await page.mouse.move(c.x, c.y); await page.mouse.down()
  await page.mouse.move(c.x + 120, c.y + 90, { steps: 5 }); await page.mouse.up()
  const after = await box()
  expect(Math.round(after.x - before.x)).toBe(120)
  void title
  // 位置不算未存修改
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)
  await expect.poll(async () => {
    const r = await (await request.get(`/api/v2/worksheets/${wsId}/precedence`, { headers: AUTH })).json() as { layout: { cards: Record<string, { x: number }> } | null }
    return r.layout?.cards[`row:${ids[0]}`]?.x
  }, { timeout: 8000 }).toBeGreaterThan(100)

  expect(await openPrecedence(page, wsId, 3)).toBe(true)
  const reloaded = await box()
  expect(Math.round(reloaded.x - before.x)).toBe(120)

  await page.getByTestId('prec-tidy').click()
  expect(Math.round((await box()).x - before.x)).toBe(0)
})

test('英文介面：說明與按鈕都是英文', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId } = await createSheet(request, 3)
  await request.patch('/api/v2/me/locale', { headers: AUTH, data: { locale: 'en' } })
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')
  await expect(page.getByTestId('prec-help-line')).toContainText('must finish before')
  await expect(page.getByTestId('prec-mk-group')).toHaveText('New group')
  await expect(page.getByTestId('jobs-save')).toHaveText('Save')
})
