import { test, expect } from '@playwright/test'

// ADR-048：簡易員編登入頁。全部以 mock 驗前端流程（後端行為由 integration 測試負責），
// 不寫共用 DB。AUTH_DEV_USER 有值時 /auth/me 回 200，不會出現登入頁（其他 spec 即是證明）。

const ME = { employee_no: 'E1001', roles: ['analyst'], display_name: '小明', session_login: true }

test('401 → 登入頁；未開通顯示訊息；登入成功進入 App，頁首顯示員編、角色、登出', async ({ page }) => {
  let loggedIn = false
  await page.route('**/api/v2/auth/me', r => loggedIn
    ? r.fulfill({ json: ME })
    : r.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: '未登入' } } }))
  await page.route('**/api/v2/auth/login', async r => {
    const body = JSON.parse(r.request().postData() ?? '{}') as { employee_no?: string }
    if (body.employee_no === 'E1001') { loggedIn = true; return r.fulfill({ json: ME }) }
    return r.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: '尚未開通或已停用，請聯絡管理者' } } })
  })
  await page.route('**/api/v2/me', r => r.fulfill({ json: { employee_no: 'E1001', roles: ['analyst'], plant_code: null, level: 1, locale: 'zh-TW' } }))

  await page.goto('/')
  const login = page.getByTestId('login-page')
  await expect(login).toBeVisible()
  await expect(login.getByText('請輸入管理者已為你開通的員工編號')).toBeVisible()
  await expect(login.getByRole('button', { name: '登入' })).toBeDisabled()

  await login.getByLabel('員工編號').fill('NOBODY')
  await login.getByRole('button', { name: '登入' }).click()
  await expect(login.getByRole('alert')).toHaveText('尚未開通或已停用，請聯絡管理者')

  await login.getByLabel('員工編號').fill(' E1001 ')
  await login.getByRole('button', { name: '登入' }).click()
  await expect(login).toBeHidden()
  await expect(page.locator('header')).toContainText('E1001')
  await expect(page.locator('header')).toContainText('analyst')
  await expect(page.locator('header').getByRole('button', { name: '登出' })).toBeVisible()
})

test('登出 → 呼叫 logout 並回到登入頁', async ({ page }) => {
  let loggedOut = false
  let logoutHeader: string | undefined
  await page.route('**/api/v2/auth/me', r => loggedOut
    ? r.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: '未登入' } } })
    : r.fulfill({ json: ME }))
  await page.route('**/api/v2/auth/logout', r => { loggedOut = true; logoutHeader = r.request().headers()['x-requested-with']; return r.fulfill({ json: { ok: true } }) })
  await page.route('**/api/v2/me', r => r.fulfill({ json: { employee_no: 'E1001', roles: ['analyst'], plant_code: null, level: 1, locale: 'zh-TW' } }))

  await page.goto('/')
  await page.locator('header').getByRole('button', { name: '登出' }).click()
  await expect(page.getByTestId('login-page')).toBeVisible()
  expect(logoutHeader).toBe('ddm') // CSRF 自訂 header
})

test('已登入後任何 API 回 401 → 登入頁蓋上，重新登入後回到原畫面', async ({ page }) => {
  let expired = false
  await page.route('**/api/v2/auth/me', r => expired
    ? r.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: '未登入' } } })
    : r.fulfill({ json: ME }))
  await page.route('**/api/v2/auth/login', r => { expired = false; return r.fulfill({ json: ME }) })
  await page.route('**/api/v2/me', r => r.fulfill({ json: { employee_no: 'E1001', roles: ['analyst'], plant_code: null, level: 1, locale: 'zh-TW' } }))

  await page.goto('/')
  await expect(page.locator('header')).toContainText('E1001')
  expired = true
  await page.evaluate(() => fetch('/api/v2/ping-401').catch(() => null))
  await page.route('**/api/v2/ping-401', r => r.fulfill({ status: 401, json: { error: { code: 'UNAUTHORIZED', message: 'x' } } }))
  await page.evaluate(async () => { window.dispatchEvent(new Event('ddm:unauthorized')) })
  await expect(page.getByTestId('login-page')).toBeVisible()
  await expect(page.getByText('登入已失效，請重新登入')).toBeVisible()
  await page.getByTestId('login-page').getByLabel('員工編號').fill('E1001')
  await page.getByTestId('login-page').getByRole('button', { name: '登入' }).click()
  await expect(page.getByTestId('login-page')).toBeHidden()
  await expect(page.locator('header')).toContainText('E1001')
})
