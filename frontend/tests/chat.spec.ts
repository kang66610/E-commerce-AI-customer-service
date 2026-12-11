import { expect, test } from '@playwright/test'

test('text support answers multiple questions, requests the order number, and keeps the conversation', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('账号').fill('customer1')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '在线客服' }).first().click()
  const conversation = page.getByRole('log', { name: '对话消息' })
  const box = page.getByLabel('客服消息')
  const send = page.getByRole('button', { name: '发送', exact: true })

  await box.fill('推荐一款五百元以内的手表，顺便查物流，最近有什么优惠？')
  await send.click()
  await expect(conversation.locator('.chat-block').filter({ hasText: '手表' }).first()).toBeVisible()
  await expect(conversation.getByText(/满 299 元减 30 元/)).toBeVisible()
  await expect(conversation.getByText(/请提供要查询的订单号/)).toBeVisible()
  const originalPath = new URL(page.url()).pathname

  await box.fill('ORD001')
  await send.click()
  await expect(conversation.getByText('千姬快运', { exact: false })).toBeVisible()
  await expect(conversation.getByText('运输中', { exact: true })).toBeVisible()

  await box.fill('这单能退吗？')
  await send.click()
  await expect(conversation.getByText(/ORD001 的退货资格/)).toBeVisible()
  await expect(conversation.getByLabel('政策来源').filter({ hasText: '签收后如何申请退货' })).toBeVisible()

  await page.reload()
  await expect(conversation.getByText(/ORD001 的退货资格/)).toBeVisible()
  await expect(conversation.locator('.chat-block').filter({ hasText: '手表' }).first()).toBeVisible()
  await page.getByRole('button', { name: '新对话' }).click()
  await expect(conversation.getByText('你好，需要查什么？')).toBeVisible()
  await page.getByRole('region', { name: '历史会话' }).locator(`a[href="${originalPath}"]`).click()
  await expect(conversation.getByText('运输中', { exact: true })).toBeVisible()
})
