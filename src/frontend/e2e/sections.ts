// 步驟 4 的分區可收合（StepSection）：測試要用到某一區的內容時先確保它是展開的。
import { expect, type Page } from '@playwright/test'

export async function openSection(page: Page, id: 'confirm' | 'distance' | 'table' | 'outline') {
  const section = page.getByTestId(`section-${id}`)
  await expect(section).toBeVisible()
  if ((await section.getAttribute('data-open')) !== 'true') await page.getByTestId(`section-${id}-toggle`).click()
  await expect(section).toHaveAttribute('data-open', 'true')
}
