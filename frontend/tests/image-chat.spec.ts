import { expect, test } from '@playwright/test'

test('a product photograph is matched in the existing chat and remains visible after reload', async ({ page }) => {
  const imagePath = process.env.TEST_VISION_IMAGE
  test.skip(!imagePath, 'Set TEST_VISION_IMAGE to a photo of a mechanical keyboard and start the configured vision worker')

  await page.goto('/login')
  await page.getByLabel('账号').fill('customer1')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '在线客服' }).first().click()
  await page.getByLabel('选择商品图片').setInputFiles(imagePath!)
  await expect(page.getByRole('img', { name: '待发送的商品图片' })).toBeVisible()
  await page.getByRole('button', { name: '发送', exact: true }).click()
  const chat = page.getByRole('log', { name: '对话消息' })
  const matches = chat.getByText(/键盘 · QJ-[A-Z0-9-]+ · 有库存/)
  await expect(matches.first()).toBeVisible({ timeout: 15000 })
  const recommendations = await matches.allTextContents()
  const photo = chat.getByRole('img', { name: '已发送的商品图片' })
  await expect.poll(async () => photo.evaluate((element: HTMLImageElement) => element.naturalWidth)).toBeGreaterThan(0)
  await page.reload()
  await expect(matches).toHaveText(recommendations)
  await expect(photo).toBeVisible()
})
