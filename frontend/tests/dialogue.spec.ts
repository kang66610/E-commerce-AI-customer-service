import { expect, test, type Page } from '@playwright/test'

// Opt in on a seeded development store. These chats persist and use the configured model.
test.skip(process.env.TEST_LIVE_DIALOGUE !== '1', '需要显式开启真实模型对话测试')
test.setTimeout(150_000)

async function customer(page: Page, account: string) {
  await page.goto('/login')
  await page.fill('#account-name', account)
  await page.fill('#account-password', process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.click('.login-submit')
  await page.waitForURL(url => url.pathname !== '/login')
  await page.goto('/customer/chat')
  const replies = page.locator('.chat-agent:has(.message-feedback)')
  return async (text: string) => {
    const next = replies.nth(await replies.count())
    await page.fill('#chat-message', text)
    await page.click('.send-button')
    await next.waitFor({ timeout: 45_000 })
    return next
  }
}

test('不同订单分别查询，切到政策后不重复查单', async ({ page }) => {
  const say = await customer(page, 'customer1')
  const mixed = await say('查 ORD001 物流，ORD002 能退吗？')
  await expect(mixed).toContainText('ORD001 的包裹')
  await expect(mixed).toContainText('ORD002 的退货资格')
  const first = await say('前一单呢？')
  await expect(first).toContainText('ORD001 的包裹')
  await expect(first).not.toContainText('退货资格')
  await expect(await say('实付多少？')).toContainText('ORD001')
  const policy = await say('那现在的会员优惠呢？')
  await expect(policy).toContainText('满 299 元减 30 元')
  await expect(policy).not.toContainText(/ORD001|订单号|哪一类商品/)
  await expect(page.locator('.agent-trace').filter({ hasText: '模型识别' }).first()).toBeVisible()
})

test('按展示顺序指代商品，切换到订单后隔离其他顾客', async ({ page }) => {
  const say = await customer(page, 'customer2')
  const list = await say('推荐500元以内的耳机')
  const sku = (await list.locator('.context-product small').nth(1).innerText()).split(' · ')[1]
  expect(sku).toBeTruthy()
  await expect(await say('第二款多少钱？')).toContainText(sku)
  await expect(await say('它还有货吗？')).toContainText(sku)
  await expect(await say('查 ORD003 的物流')).toContainText('ORD003 的包裹')
  await expect(await say('那能退吗？')).toContainText('ORD003 的退货资格')
  await expect(await say('查 ORD001 的物流')).toContainText('没有查到订单')
  await expect(await say('这单能退吗？')).toContainText('请提供')
  await expect(page.locator('.agent-trace').filter({ hasText: '模型识别' }).first()).toBeVisible()
})
