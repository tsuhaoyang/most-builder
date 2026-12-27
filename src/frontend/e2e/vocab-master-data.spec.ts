/**
 * 主數據管理 → 詞彙庫：白話欄名、新增時的重複提示、操作回饋、不能刪除說明 —— Type A（Mocked-API）。
 */
import { test, expect, type Page } from '@playwright/test'

const ME = { employee_no: 'TEST_ANALYST', roles: ['analyst'], level: 1, locale: 'zh-TW' }
const mk = (id: string, zh: string, en: string | null, kind = 'part', active = true) => ({
  id, kind, name_zh: zh, name_en: en, source_system: 'manual', is_active: active, name_en_state: 'reviewed',
})

async function open(page: Page, items: ReturnType<typeof mk>[], gets: string[] = []) {
  await page.route('**/api/v2/**', async route => {
    const req = route.request()
    const url = new URL(req.url())
    const json = (b: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(b) })
    if (url.pathname.endsWith('/me')) return json(ME)
    if (url.pathname === '/api/v2/vocab' && req.method() === 'GET') { gets.push(url.search); return json(items) }
    if (url.pathname === '/api/v2/vocab' && req.method() === 'POST') {
      const body = req.postDataJSON() as { name_zh: string; kind: string }
      const row = mk('new-1', body.name_zh, null, body.kind)
      items.push(row)
      return json(row)
    }
    if (url.pathname.startsWith('/api/v2/vocab/') && req.method() === 'PATCH') {
      const id = url.pathname.split('/').pop()
      const it = items.find(i => i.id === id)!
      Object.assign(it, req.postDataJSON())
      return json(it)
    }
    return json([])
  })
  await page.goto('/')
  await page.getByRole('button', { name: /主數據管理/ }).click()
}

test('欄名白話、不能刪除說明', async ({ page }) => {
  await open(page, [mk('a', '螺絲', 'screw')])
  await expect(page.getByRole('columnheader', { name: '類別' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: '來源' })).toBeVisible()
  await expect(page.getByPlaceholder('搜尋名稱…')).toBeVisible()
  await expect(page.getByTestId('vocab-no-delete')).toContainText('只能停用')
  await expect(page.locator('body')).not.toContainText(/WorkVocabItem|MotionTemplate|source_system|name_zh/)
})

test('新增：留空有說明；同名（不分大小寫、含英文名）先提示，仍要新增才建立', async ({ page }) => {
  const gets: string[] = []
  await open(page, [mk('a', '螺絲', 'Screw')], gets)
  await page.getByRole('button', { name: '+ 新增詞彙' }).click()
  await expect(page.getByTestId('vocab-need-name')).toHaveText('請先填名稱')
  await page.getByPlaceholder('中文詞彙名稱').fill('  screw ')
  await expect(page.getByTestId('vocab-dup')).toContainText('已有「螺絲」（零件）')
  // 查重用後端的 q 節選（只查輸入的名稱），不拉整份清單；輸入停下來才查一次
  const dupGets = gets.filter(g => g.includes('q=screw'))
  expect(dupGets.length).toBeGreaterThan(0)
  expect(gets.some(g => g.includes('limit=500') && !g.includes('q='))).toBe(false)
  await expect(page.getByRole('button', { name: '建立', exact: true })).toBeDisabled()
  await page.getByTestId('vocab-dup-force').click()
  await page.getByRole('button', { name: '建立', exact: true }).click()
  await expect(page.getByTestId('vocab-ok-msg')).toHaveText('已新增「screw」')
})

test('停用：訊息說明已移到清單底部，列排到最後', async ({ page }) => {
  await open(page, [mk('a', '螺絲', null), mk('b', '起子', null, 'tool')])
  await page.getByRole('button', { name: '停用', exact: true }).first().click()
  await expect(page.getByTestId('vocab-ok-msg')).toHaveText('已停用「螺絲」，已移到清單底部')
  await expect(page.locator('[data-testid^=vocab-row-]').last()).toContainText('螺絲')
})
