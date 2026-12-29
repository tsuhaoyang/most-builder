/**
 * ADR-046 工序關係頁 UI：建 group／atomic group、跨 group atomic 被擋、拖線、環被擋、刪線、復原、
 * 儲存後線還在、匯出 CSV predecessors＝拉的線（經 Kahn 重編號對應）、舊的排換算、凍結版本唯讀、後端錯誤。
 * 需 dev server（__ddmTest, import.meta.env.DEV）＋真後端；沒有 hook 就 skip。
 */
import { test, expect } from '@playwright/test'
import { AUTH, createSheet, drag, edgeOf, getPrec, nodeOf, openPrecedence, publish, rowOf, seeded, tick } from './support/precedence'

// 畫布上方多了一列工具列，預設 720 高的視窗放不下整個畫布：用高一點的視窗
test.use({ viewport: { width: 1280, height: 900 } })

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


// ── 盲測（UAT）修正 ──

test('通用動作在 group 裡：先確認才移出；Ctrl+Z 一次還原 group 與「通用」', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  await tick(page, ids[0], ids[1]); await page.getByTestId('prec-mk-group').click()
  await expect(rowOf(page, ids[0]).getByTestId('tag-g')).toHaveText('G1')
  await nodeOf(page, ids[0]).locator('rect').first().click()
  const sel = page.getByTestId('drawer-general-select')

  // 取消：什麼都不變
  let msg = ''
  page.once('dialog', d => { msg = d.message(); void d.dismiss() })
  await sel.selectOption('take_unit')
  expect(msg).toContain('通用動作不能在 group 裡')
  await expect(rowOf(page, ids[0]).getByTestId('tag-g')).toHaveText('G1')
  await expect(sel).toHaveValue('')

  // 確認：移出 group 並標成通用
  page.once('dialog', d => { void d.accept() })
  await sel.selectOption('take_unit')
  await expect(rowOf(page, ids[0]).getByTestId('tag-g')).toHaveCount(0)
  await expect(sel).toHaveValue('take_unit')

  // Ctrl+Z 一次還原兩件事
  await page.getByTestId('prec-svg').click({ position: { x: 5, y: 5 } })
  await page.keyboard.press('Control+z')
  await expect(rowOf(page, ids[0]).getByTestId('tag-g')).toHaveText('G1')
  await nodeOf(page, ids[0]).locator('rect').first().click()
  await expect(page.getByTestId('drawer-general-select')).toHaveValue('')
})

test('動作設定（離線）進同一個復原堆疊', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  await nodeOf(page, ids[0]).locator('rect').first().click()
  await page.getByTestId('attr-offline').check()
  await expect(page.getByTestId('attr-offline')).toBeChecked()
  await page.getByTestId('prec-undo').click()
  await nodeOf(page, ids[0]).locator('rect').first().click()
  await expect(page.getByTestId('attr-offline')).not.toBeChecked()
})

// 以畫布左上角為原點（頁面上方內容高度不同時，螢幕座標會整體平移）
const boxes = async (page: import('@playwright/test').Page, ids: string[]) => {
  const o = (await page.getByTestId('prec-svg').boundingBox())!
  return Promise.all(ids.map(async id => { const b = await nodeOf(page, id).locator('rect').first().boundingBox(); return b && { x: Math.round(b.x - o.x), y: Math.round(b.y - o.y) } }))
}

test('刪線後所有方塊位置不變', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 8)
  test.skip(!(await openPrecedence(page, wsId, 8)), '需 dev server 暴露 __ddmTest')

  await drag(page, ids[0], ids[1])
  await drag(page, ids[1], ids[2])
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(2)
  const before = await boxes(page, ids)
  await edgeOf(page, ids[0], ids[1]).dispatchEvent('click')
  await page.getByTestId('prec-edge-delete').click()
  await expect(page.locator('[data-testid^="edge-"]')).toHaveCount(1)
  expect(await boxes(page, ids)).toEqual(before)
  // 存檔、重新載入後也不動
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)
  await page.waitForTimeout(900)
  await openPrecedence(page, wsId, 8)
  expect(await boxes(page, ids)).toEqual(before)
})

test('載入時重疊的方塊被推開', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 3)
  const cards = Object.fromEntries(ids.map(id => [`row:${id}`, { x: 0, y: 0 }]))
  const r = await request.put(`/api/v2/worksheets/${wsId}/precedence/layout`, { headers: AUTH, data: { layout: { cards } } })
  expect(r.status(), await r.text()).toBe(200)
  test.skip(!(await openPrecedence(page, wsId, 3)), '需 dev server 暴露 __ddmTest')

  const bs = await Promise.all(ids.map(id => nodeOf(page, id).locator('rect').first().boundingBox()))
  for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
    const a = bs[i]!; const b = bs[j]!
    expect(a.y + a.height <= b.y + 1 || b.y + b.height <= a.y + 1 || a.x + a.width <= b.x || b.x + b.width <= a.x, `#${i + 1} 與 #${j + 1} 重疊`).toBe(true)
  }
})

test('atomic 成員次數大於 1：建的當下警告（不阻擋），方塊與右欄都有；匯出錯誤用名稱不帶 UUID，可「去看」', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 4, { freqs: [1, 6, 1, 6] })
  test.skip(!(await openPrecedence(page, wsId, 4)), '需 dev server 暴露 __ddmTest')

  await tick(page, ids[0], ids[1]); await page.getByTestId('prec-mk-group').click()
  await tick(page, ids[0], ids[1]); await page.getByTestId('prec-mk-atomic').click()
  await expect(page.getByTestId('atomic-wcub1')).toBeVisible()   // 不阻擋
  await expect(page.getByTestId('prec-toast')).toContainText('#2 做 6 次')
  await expect(page.getByTestId('prec-toast')).toContainText('被擋')
  await expect(page.getByTestId('prec-qty-warn-wcub1')).toContainText('#2 做 6 次')
  await expect(page.getByTestId('atomic-qty-wcub1')).toBeVisible()
  await nodeOf(page, ids[1]).locator('rect').first().click()
  await expect(page.getByTestId('panel-qty-warn')).toContainText('#2 做 6 次')

  // 存檔 → 匯出頁：錯誤清單用「#序號 名稱」，沒有 UUID；有「去看」
  await page.getByTestId('jobs-save').click()
  await expect(page.getByTestId('prec-dirty')).toHaveCount(0)
  await page.getByTestId('subview-export').click()
  const list = page.getByTestId('export-error-list')
  await expect(list).toContainText('E_ATOMIC_QUANTITY', { timeout: 15000 })
  await expect(list).toContainText('#2')
  expect(await list.innerText()).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/)
  await list.getByTestId('export-goto').first().click()
  await expect(page.getByTestId('prec-node-panel')).toBeVisible()

  // W_AUTO_GROUP_FOR_LOT：次數 > 1 又沒有 group 的 #4，白話說明會自動開 group（9000 起）
  await expect(page.getByTestId('notices')).toContainText('9000')
})

test('畫布：整張放進畫面、回到最左上、縮放比例、搜尋跳到動作、視野捲到空白處有「回到內容」', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const n = 40
  const { wsId, ids } = await createSheet(request, n)
  test.skip(!(await openPrecedence(page, wsId, n)), '需 dev server 暴露 __ddmTest')
  const pct = async () => parseInt((await page.getByTestId('canvas-zoom-pct').innerText()).replace('%', ''), 10)

  await expect(page.getByTestId('canvas-tip')).toContainText('Ctrl＋滾輪')
  expect(await pct()).toBe(100)
  await page.getByTestId('canvas-zoom-in').click()
  expect(await pct()).toBe(125)
  await page.getByTestId('canvas-zoom-out').click()
  expect(await pct()).toBe(100)

  await page.getByTestId('canvas-fit').click()
  expect(await pct()).toBeLessThan(100)
  const cb = (await page.getByTestId('prec-svg').boundingBox())!
  for (const id of [ids[0], ids[n - 1]]) {
    const b = (await nodeOf(page, id).locator('rect').first().boundingBox())!
    expect(b.x >= cb.x - 1 && b.x + b.width <= cb.x + cb.width + 1 && b.y >= cb.y - 1 && b.y + b.height <= cb.y + cb.height + 1, `${id} 在畫面內`).toBe(true)
  }
  const fitPct = await pct()
  await page.getByTestId('canvas-home').click()
  expect(await pct()).toBe(fitPct)

  // 搜尋：點一下跳到並選取（原本在畫面外）
  await page.getByTestId('canvas-zoom-in').click()
  await page.getByTestId('canvas-search').fill('#37')
  await page.getByTestId(`canvas-hit-${ids[36]}`).dispatchEvent('click')
  await expect(page.getByTestId('prec-node-panel')).toBeVisible()
  const b37 = (await nodeOf(page, ids[36]).locator('rect').first().boundingBox())!
  expect(b37.x >= cb.x - 1 && b37.x + b37.width <= cb.x + cb.width + 1, '選到的動作捲進視野').toBe(true)

  // 捲到空白處 → 出現「回到內容」
  await page.mouse.move(cb.x + cb.width / 2, cb.y + cb.height / 2)
  await page.mouse.wheel(0, 200000)
  await expect(page.getByTestId('canvas-back')).toBeVisible()
  await page.getByTestId('canvas-back').click()
  await expect(page.getByTestId('canvas-back')).toHaveCount(0)
})

test('說明：「要處理」有解釋；兩個方向有例句', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const { wsId, ids } = await createSheet(request, 2)
  test.skip(!(await openPrecedence(page, wsId, 2)), '需 dev server 暴露 __ddmTest')
  await nodeOf(page, ids[0]).locator('rect').first().click()
  await expect(page.getByTestId('panel-dir-help')).toContainText('#3 要先做完 #2，等於 #2 做完才能做 #3')
})

test('新建工時表（ADR-046 追記）：寫入沒有排資料的列，進工序關係頁沒有任何警告', async ({ page, request }) => {
  test.skip(!(await seeded(request)), 'demo worksheet 未種')
  const products = (await (await request.get('/api/v2/products', { headers: AUTH })).json()) as Array<{ id: string }>
  const skus = (await (await request.get(`/api/v2/skus?product_id=${products[0].id}`, { headers: AUTH })).json()) as Array<{ id: string }>
  test.skip(!skus.length, '沒有 SKU')
  const made = await request.post(`/api/v2/skus/${skus[0].id}/worksheets`, { headers: AUTH, data: { model_label: `e2e-explicit-${Date.now()}` } })
  expect(made.status(), await made.text()).toBe(201)
  const wsId = ((await made.json()) as { worksheet_id: string }).worksheet_id
  const OBJ = '66666666-6666-6666-6666-666666666666'
  const GM = { seq: 'GM', rule_set_code: 'MINIMOST_FACTORY_V1', a0: { reach_cm: 20 }, g2: { g_code: 'g_grasp' }, a3: { reach_cm: 25 }, p5: { p_base_code: 'p_place_none' } }
  const rows = [1, 2].map((n) => ({ id: crypto.randomUUID(), seq_no: n, hand: 'RH', object_vocab_id: OBJ, frequency: 1, narrative: `動作${n}`, cycle: GM, wi_group: '作業1' }))
  const saved = await request.put(`/api/v2/worksheets/${wsId}`, { headers: AUTH, data: { rows } })
  expect(saved.status(), await saved.text()).toBe(200)
  const p = await getPrec(request, wsId)
  expect(p.mode).toBe('explicit')
  test.skip(!(await openPrecedence(page, wsId, 2)), '需 dev server 暴露 __ddmTest')
  await expect(page.getByTestId('prec-level-note')).toHaveCount(0)
  await expect(page.getByTestId('prec-derive-issue')).toHaveCount(0)
  await expect(page.getByText(/E_LEVEL_INVALID|R3_ORPHAN/)).toHaveCount(0)
})
