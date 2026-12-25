import { expect, test } from '@playwright/test'

test.skip(process.env.TEST_LIVE_CONCURRENCY !== '1', '需要真实模型和本地验收账号')
test.setTimeout(210_000)

test('同一会话双标签提交保留未发送草稿并按轮次回复', async ({ page, context }) => {
  await page.goto('/login')
  await page.fill('#account-name', 'customer1')
  await page.fill('#account-password', process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.click('.login-submit')
  await page.waitForURL(url => url.pathname !== '/login')
  await page.goto('/customer/chat')
  const reply = '.chat-agent:has(.message-feedback)'
  await page.fill('#chat-message', '查一下 ORD001 的物流')
  await page.click('.send-button')
  await page.locator(reply).first().waitFor()
  const other = await context.newPage()
  await other.goto(page.url())
  await other.locator(reply).first().waitFor()
  const tabs = [page, other]
  const questions = ['那能退吗？', '实付多少？']
  await Promise.all(tabs.map((tab, i) => tab.fill('#chat-message', questions[i])))
  const statuses = await Promise.all(tabs.map(async tab => {
    const response = tab.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/turns'))
    await tab.click('.send-button')
    return (await response).status()
  }))
  expect([...statuses].sort()).toEqual([202, 409])
  const deferred = statuses.indexOf(409)
  const next = tabs[deferred]
  await next.locator(reply).nth(1).waitFor()
  await expect(next.locator('#chat-message')).toHaveValue(questions[deferred])
  await next.click('.send-button')
  await next.locator(reply).nth(2).waitFor()
  await page.reload()
  await expect(page.locator(reply)).toHaveCount(3)
  const messages = page.locator('.chat-row .document-text')
  await expect(messages).toHaveCount(6)
  for (const [i, index] of [1 - deferred, deferred].entries()) {
    await expect(messages.nth(2 + 2 * i)).toHaveText(questions[index])
    await expect(messages.nth(3 + 2 * i)).toHaveText(index === 0 ? /ORD001.*退货资格/ : /ORD001.*实付/)
  }
})

test('四个并发会话保持各自的订单、商品和追问顺序', async ({ browser, baseURL }) => {
  const orders = ['ORD001', 'ORD003', 'ORD002', 'ORD004']
  const categories = ['耳机', '键盘', '手表', '音箱']
  const pages = await Promise.all(orders.map(() => browser.newPage({ baseURL })))
  try {
    await Promise.all(pages.map(async (page, i) => {
      await page.goto('/login')
      await page.fill('#account-name', 'customer' + (1 + i % 2))
      await page.fill('#account-password', process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
      await page.click('.login-submit')
      await page.waitForURL(url => url.pathname !== '/login')
      await page.goto('/customer/chat')
      await page.locator('#chat-message').waitFor()
    }))
    const sku: string[] = []
    const started = performance.now()
    for (let round = 0; round < 5; round++) {
      await Promise.all(pages.map((page, i) => page.fill('#chat-message', [
        '查一下 ' + orders[i] + ' 的物流', '那能退吗？', '实付多少？',
        '推荐1000元以内的' + categories[i], '第二款多少钱？',
      ][round])))
      const times = await Promise.all(pages.map(async (page, i) => {
        const start = performance.now()
        await page.click('.send-button')
        await page.waitForFunction(n => document.querySelectorAll('.chat-agent .message-feedback').length > n,
          round, { timeout: 45_000 })
        const ms = Math.round(performance.now() - start)
        const replies = page.locator('.chat-agent:has(.message-feedback)')
        await expect(replies).toHaveCount(round + 1)
        const current = replies.nth(round)
        const text = await current.innerText()
        if (round < 3) {
          expect.soft(text).toContain(orders[i])
          expect.soft(text).toMatch([/物流|包裹/, /退货资格/, /实付|支付/][round])
          for (const other of orders.filter(x => x !== orders[i])) expect.soft(text).not.toContain(other)
        } else {
          expect.soft(text).toContain(categories[i])
          const products = current.locator('.context-product small')
          if (round === 3) sku[i] = (await products.nth(1).innerText()).split(' · ')[1]
          else expect.soft(text).toContain(sku[i])
        }
        return ms
      }))
      console.log('round', round + 1, times)
    }
    console.log('elapsed', Math.round(performance.now() - started), pages.map(p => p.url().split('/').pop()))
    for (const page of pages) await expect(page.locator('.agent-trace').filter({ hasText: '模型识别' }).first()).toBeVisible()
  } finally {
    await Promise.all(pages.map(page => page.close()))
  }
})
