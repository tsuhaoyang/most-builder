import { test, expect } from '@playwright/test'

// ADR-048：使用者管理「新增使用者（開通員編）」表單。POST 與清單皆 mock，不寫共用 DB。
test('admin 事先新增使用者：員編、名稱、角色送出到 POST /admin/users', async ({ page }) => {
  const users = [{ employee_no: 'IEC141289', external_user_id: null, display_name: 'Admin', roles: ['admin'], site_ids: [], is_active: true }]
  let posted: Record<string, unknown> | null = null
  await page.route('**/api/v2/admin/users', async r => {
    if (r.request().method() === 'POST') {
      posted = JSON.parse(r.request().postData() ?? '{}')
      users.push({ employee_no: String(posted!.employee_no), external_user_id: null, display_name: String(posted!.display_name),
        roles: posted!.roles as string[], site_ids: [], is_active: true })
      return r.fulfill({ json: users[users.length - 1] })
    }
    return r.fulfill({ json: users })
  })

  await page.goto('/')
  await page.locator('nav').first().getByRole('button', { name: '使用者管理' }).click()
  await expect(page.getByText('新增使用者（開通員工編號）')).toBeVisible()
  const form = page.locator('div', { has: page.getByText('新增使用者（開通員工編號）') }).last()
  await form.getByPlaceholder('IECxxxxxx').fill(' E2002 ')
  await form.getByLabel('名稱').fill('小華')
  await form.getByRole('checkbox', { name: 'approver' }).check()
  await form.getByRole('button', { name: '儲存' }).click()
  await expect(page.getByRole('cell', { name: 'E2002' })).toBeVisible()
  expect(posted).toMatchObject({ employee_no: 'E2002', display_name: '小華', roles: ['analyst', 'approver'] })
})
