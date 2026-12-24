import { expect, test } from '@playwright/test'

test('clearing the header search restores the full catalog', async ({ page }) => {
  await page.goto('/products')
  const heading = page.locator('.store-page-heading')
  await expect(page.getByRole('heading', { name: '挑选一件喜欢的' })).toBeVisible()
  await expect(heading).toContainText(/共 [1-9]\d* 件/)
  const allProducts = await heading.textContent()
  const input = page.getByPlaceholder('搜索商品、品类或 SKU')
  await input.fill('耳机')
  await page.getByRole('button', { name: '搜索全部商品', exact: true }).click()
  await expect(page).toHaveURL(/\/products\?q=/)
  await expect(heading).toContainText('搜索「耳机」')
  await page.getByRole('button', { name: '清空搜索' }).click()
  await expect(page).toHaveURL(/\/products$/)
  await expect(input).toHaveValue('')
  await expect(heading).not.toContainText('搜索「耳机」')
  await expect(heading).toHaveText(allProducts ?? '')
})
