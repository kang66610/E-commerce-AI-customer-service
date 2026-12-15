import { expect, test } from '@playwright/test'

test('the browser replays an accepted request whose response was lost without creating a duplicate ticket', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('账号').fill('customer1')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '在线客服' }).first().click()

  const sent: string[] = []
  const statuses: number[] = []
  await page.route('**/api/v1/conversations/*/turns', async route => {
    if (route.request().method() !== 'POST') return route.continue()
    const { client_message_id } = route.request().postDataJSON()
    sent.push(client_message_id)
    const response = await route.fetch({ maxRetries: 0 })
    statuses.push(response.status())
    if (sent.length === 1) return route.abort('failed')
    await route.fulfill({ response })
  })

  const question = '请帮我转人工'
  const chat = page.getByRole('log', { name: '对话消息' })
  await page.getByLabel('客服消息').fill(question)
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await page.getByRole('button', { name: '重试提交' }).click()
  await expect(chat.getByText(/已转人工，工单/)).toBeVisible()
  expect(statuses).toEqual([202, 200])
  expect(sent).toHaveLength(2)
  expect(sent[1]).toBe(sent[0])
  await expect(chat.getByText(question, { exact: true })).toHaveCount(1)
  await expect(chat.getByRole('button', { name: /^查看工单 TK/ })).toHaveCount(1)

  await page.reload()
  await expect(chat.getByText(question, { exact: true })).toHaveCount(1)
  await expect(chat.getByRole('button', { name: /^查看工单 TK/ })).toHaveCount(1)
})

test('the browser reconnects a dropped event stream and renders one committed reply', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('账号').fill('customer1')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '在线客服' }).first().click()

  let streamRequests = 0
  await page.route('**/api/v1/conversations/*/turns/*', async route => {
    if (streamRequests < 2) return route.abort('failed')
    await route.continue()
  })
  await page.route('**/api/v1/conversations/*/turns/*/events', async route => {
    streamRequests += 1
    if (streamRequests > 1) return route.continue()
    await route.fulfill({
      contentType: 'text/event-stream',
      body: 'retry: 150\nid: 0\nevent: attempt\ndata: {"attempt":1}\n\n',
    })
  })
  await page.getByLabel('客服消息').fill('请帮我转人工')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  const log = page.getByRole('log', { name: '对话消息' })
  await expect(log.getByRole('button', { name: /^查看工单 TK/ })).toHaveCount(1)
  expect(streamRequests).toBeGreaterThanOrEqual(2)
})
