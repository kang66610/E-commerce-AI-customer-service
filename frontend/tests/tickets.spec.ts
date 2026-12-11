import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, account: string) {
  await page.goto('/login')
  await page.getByLabel('账号').fill(account)
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login$/)
}

test('reuses a return ticket, allows one concurrent claim and delivers the result in the original chat', async ({ page, browser }) => {
  test.setTimeout(60_000)
  await login(page, 'customer2')
  await page.getByRole('link', { name: '在线客服' }).first().click()
  const chat = page.getByRole('log', { name: '对话消息' })
  const composer = page.getByLabel('客服消息')
  const send = page.getByRole('button', { name: '发送', exact: true })
  async function ask(text: string) {
    await composer.fill(text)
    await send.click()
  }
  await ask('我要申请退货')
  await expect(chat.getByText(/请提供要查询的订单号/)).toBeVisible()
  await ask('单号是 ORD003')
  await expect(chat.getByText(/退货申请已提交/)).toBeVisible()
  const originalConversation = page.url()
  const card = chat.getByRole('button', { name: /^查看工单 TK/ })
  const label = (await card.first().getAttribute('aria-label'))!
  const ticketNo = label.replace('查看工单 ', '')

  await ask('可以帮我给 ORD003 申请退货吗？')
  await expect(chat.getByText(/这项诉求已有工单/)).toBeVisible()
  await expect(card).toHaveCount(2)
  expect(await card.evaluateAll(buttons => new Set(buttons.map(button => button.getAttribute('aria-label'))).size)).toBe(1)

  const contexts = await Promise.all([browser.newContext(), browser.newContext()])
  try {
    const staff = await Promise.all(contexts.map(context => context.newPage()))
    await Promise.all(staff.map(async (agent, index) => {
      await login(agent, `staff${index + 1}`)
      await agent.getByRole('button', { name: `查看 ${ticketNo}`, exact: true }).click()
      await expect(agent.getByRole('button', { name: '认领工单' })).toBeVisible()
    }))
    const answers = await Promise.all(staff.map(async agent => {
      const response = agent.waitForResponse(result => result.url().endsWith(`/tickets/${ticketNo}/actions`) && result.request().method() === 'POST')
      await agent.getByRole('button', { name: '认领工单' }).click()
      return (await response).status()
    }))
    expect([...answers].sort()).toEqual([200, 409])
    const winner = staff[answers.indexOf(200)]
    const other = staff[answers.indexOf(409)]
    await expect(other.getByRole('alert').filter({ hasText: /工单已被其他人更新/ })).toBeVisible()
    await expect(chat.getByText(/已由人工客服接手/)).toBeVisible({ timeout: 12000 })

    await winner.getByLabel('回复顾客').fill('已核对订单，请补充商品包装情况。')
    await winner.getByRole('button', { name: '发送回复' }).click()
    await expect(chat.getByText('已核对订单，请补充商品包装情况。', { exact: true })).toBeVisible({ timeout: 12000 })

    await chat.getByRole('button', { name: label }).first().click()
    const customerDetail = page.getByRole('region', { name: '顾客工单详情' })
    await customerDetail.getByLabel('补充工单信息').fill('商品和外包装都已保留。')
    await customerDetail.getByRole('button', { name: '提交补充' }).click()
    await expect(chat.getByText('商品和外包装都已保留。', { exact: true })).toBeVisible()
    await winner.getByRole('button', { name: '刷新队列' }).click()
    await expect(winner.getByText('商品和外包装都已保留。', { exact: true })).toBeVisible()

    await winner.getByLabel('处理结果').fill('售后已审核，退货指引已确认。')
    await winner.getByRole('button', { name: '确认结案' }).click()
    const closedMessage = new RegExp(`^工单 ${ticketNo} 已结案。`)
    await expect(chat.getByText(closedMessage)).toBeVisible({ timeout: 12000 })
    await expect(customerDetail.getByText('售后已审核，退货指引已确认。', { exact: true })).toBeVisible()
    await expect(page).toHaveURL(originalConversation)
    await page.reload()
    await expect(chat.getByText(closedMessage)).toBeVisible()

    await page.getByRole('button', { name: '新对话' }).click()
    await page.getByRole('button', { name: '转人工', exact: true }).click()
    await expect(chat.getByText(/已转人工，工单/)).toBeVisible()
  } finally { await Promise.all(contexts.map(context => context.close())) }
})
