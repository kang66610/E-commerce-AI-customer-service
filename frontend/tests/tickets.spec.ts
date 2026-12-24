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
  const itemPrompt = chat.getByText(/请确认要退哪件商品/)
  await expect(itemPrompt).toBeVisible()
  await expect(itemPrompt).toContainText(/）。/)
  const sku = (await itemPrompt.textContent())!.match(/QJ-[A-Z0-9-]+/)![0]
  await ask(sku)
  await expect(chat.getByText(/退货申请已提交/)).toBeVisible()
  const originalConversation = page.url()
  const card = chat.getByRole('button', { name: /^查看工单 TK/ })
  const label = (await card.first().getAttribute('aria-label'))!
  const ticketNo = label.replace('查看工单 ', '')

  await ask(`可以帮我给 ORD003 的 ${sku} 申请退货吗？`)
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

test('a reassigned ticket waits for evidence and returns results in a linked conversation', async ({ page, browser }) => {
  test.setTimeout(90_000)
  await login(page, 'customer2')
  await page.getByRole('link', { name: '在线客服' }).first().click()
  const orders = await page.request.get('/api/v1/customer/orders')
  const sku = (await orders.json()).items.find((order: { order_no: string }) => order.order_no === 'ORD003').items[1].sku
  const chat = page.getByRole('log', { name: '对话消息' })
  const request = `帮我给 ORD003 的 ${sku} 申请退货`
  const ask = async () => {
    await page.getByLabel('客服消息').fill(request)
    await page.getByRole('button', { name: '发送', exact: true }).click()
  }
  await ask()
  const card = chat.getByRole('button', { name: /^查看工单 TK/ })
  await expect(card).toHaveCount(1)
  const label = (await card.getAttribute('aria-label'))!
  const ticketNo = label.replace('查看工单 ', '')
  const original = page.url()
  await page.getByRole('button', { name: '新对话' }).click()
  await ask()
  await expect(chat.getByRole('button', { name: label })).toBeVisible()
  await expect(page).not.toHaveURL(original)
  await chat.getByRole('button', { name: label }).click()
  const customer = page.getByRole('region', { name: '顾客工单详情' })
  const contexts = await Promise.all([browser.newContext(), browser.newContext(), browser.newContext()])
  try {
    const [first, admin, second] = await Promise.all(contexts.map(context => context.newPage()))
    await login(first, 'staff1')
    await first.getByRole('button', { name: `查看 ${ticketNo}`, exact: true }).click()
    await first.getByRole('button', { name: '认领工单' }).click()
    await expect(first.getByLabel('交接信息')).toContainText('ORD003')
    await first.getByLabel('工单优先级').selectOption('high')
    await first.getByRole('button', { name: '保存优先级' }).click()
    await expect(first.getByText('优先级已更新。')).toBeVisible()
    await first.getByLabel('需要顾客补充').fill('请提供故障照片')
    await first.getByRole('button', { name: '请求补充' }).click()
    await expect(customer.getByText('等待顾客补充', { exact: true })).toBeVisible({ timeout: 15_000 })
    await expect(customer.locator('.notice')).toHaveText('请提供故障照片')

    await login(admin, 'admin')
    await admin.goto('/staff')
    await admin.getByRole('button', { name: `查看 ${ticketNo}`, exact: true }).click()
    const roster = admin.getByLabel('指派客服')
    await expect(roster.locator('option')).toHaveCount(3)
    const current = await roster.inputValue()
    const next = (await roster.locator('option').evaluateAll(options => options.map(option => (option as HTMLOptionElement).value)))
      .find(value => value && value !== current)!
    await roster.selectOption(next)
    await admin.getByRole('button', { name: '保存指派' }).click()
    await expect(admin.getByText('工单已指派。')).toBeVisible()

    await customer.getByLabel('补充工单信息').fill('故障凭证已上传')
    const png = await page.evaluate(() => {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 48
      const context = canvas.getContext('2d')!
      context.fillStyle = '#31588a'
      context.fillRect(0, 0, 48, 48)
      return canvas.toDataURL().split(',')[1]
    })
    await customer.getByLabel('添加图片凭证').setInputFiles({
      name: 'evidence.png', mimeType: 'image/png',
      buffer: Buffer.from(png, 'base64'),
    })
    await customer.getByRole('button', { name: '提交补充' }).click()
    await expect(customer.getByText('处理中', { exact: true })).toBeVisible()

    await login(second, 'staff2')
    await second.getByRole('button', { name: `查看 ${ticketNo}`, exact: true }).click()
    await expect(second.getByText('故障凭证已上传', { exact: true })).toBeVisible()
    const evidence = second.getByAltText('顾客补充的图片凭证')
    await expect(evidence).toBeVisible()
    await expect.poll(() => evidence.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(0)
    expect((await first.request.get((await evidence.getAttribute('src'))!)).status()).toBe(404)
    await second.getByLabel('处理结果').fill('已核实凭证，已同步退货指引。')
    await second.getByRole('button', { name: '确认结案' }).click()
    await expect(customer.getByText('已核实凭证，已同步退货指引。', { exact: true })).toBeVisible({ timeout: 15_000 })
    await customer.getByRole('button', { name: '重新打开工单' }).click()
    await expect(customer.getByText('处理中', { exact: true })).toBeVisible()
    await page.goto(original)
    await expect(chat.getByText(/已重新打开/)).toBeVisible()
  } finally { await Promise.all(contexts.map(context => context.close())) }
})

for (const exchange of [false, true]) {
test(exchange ? 'exchange follows a separate logistics lookup and the replacement survives a new chat'
  : 'the customer records return shipment and staff accepts the inspected item', async ({ page, browser }) => {
  test.setTimeout(60_000)
  const ops = await browser.newContext()
  try {
    const admin = await ops.newPage()
    await login(admin, 'admin')
    async function post(path: string, data: object, method = 'POST') {
      const csrf = await admin.request.get('/api/v1/auth/csrf')
      const response = await admin.request.fetch(`/api/v1${path}`, {
        data, method, headers: { 'X-CSRF-Token': (await csrf.json()).csrf_token },
      })
      expect(response.ok()).toBeTruthy()
      return response.json()
    }
    const buyers = await (await admin.request.get('/api/v1/admin/customers')).json()
    const catalog = await (await admin.request.get('/api/v1/admin/products?status=active')).json()
    const buyer = buyers.items.find((entry: { login_name: string }) => entry.login_name === 'customer2')
    const purchase = await post('/admin/orders', { customer_id: buyer.id, items: [{ product_id: catalog.items[0].id, quantity: 1 }] })
    await post(`/admin/orders/${purchase.id}/shipment`, {
      carrier: '商家快递', tracking_no: `RETTEST${Date.now()}`, status: 'delivered', delivered_at: new Date().toISOString(),
    }, 'PUT')

    await login(page, 'customer2')
    await page.getByRole('link', { name: '在线客服' }).first().click()
    async function send(text: string) {
      await page.getByLabel('客服消息').fill(text)
      await page.getByRole('button', { name: '发送', exact: true }).click()
    }
    if (exchange) {
      await send('商品坏了，我想换货，顺便查另一单 ORD004')
      await expect(page.getByRole('log').getByText(/ORD004 的包裹状态/)).toBeVisible()
      await expect(page.getByRole('log').getByText(/请提供换货商品的订单号和 SKU/)).toBeVisible()
      await send(`${purchase.order_no} ${purchase.items[0].sku}`)
    } else {
      await send(`帮我给 ${purchase.order_no} 申请退货`)
    }
    const card = page.getByRole('log').getByRole('button', { name: /^查看工单 TK/ })
    await expect(card).toHaveCount(1)
    const number = (await card.getAttribute('aria-label'))!.replace('查看工单 ', '')
    await card.click()
    const customerCase = page.getByRole('region', { name: '商品售后进度' })
    await expect(customerCase.getByText('待审核', { exact: true })).toBeVisible()

    await admin.goto('/staff')
    await admin.getByRole('button', { name: `查看 ${number}`, exact: true }).click()
    const staffCase = admin.getByRole('region', { name: '商品售后进度' })
    await staffCase.getByRole('button', { name: exchange ? '批准换货' : '批准退货' }).click()
    await customerCase.getByLabel('寄回运单号').fill('RET90001')
    await customerCase.getByRole('button', { name: '提交寄回运单' }).click()
    await expect(customerCase.getByText('已登记寄回，等待验收')).toBeVisible()
    await admin.getByRole('button', { name: '刷新队列' }).click()
    await staffCase.getByRole('button', { name: '通过验收' }).click()
    if (exchange) {
      await staffCase.getByLabel('换出商品运单号').fill('REPLACE5001')
      await staffCase.getByRole('button', { name: '登记换出商品' }).click()
      await staffCase.getByRole('button', { name: '确认换货完成' }).click()
      await page.getByRole('button', { name: '新对话' }).click()
      await send('继续上次换货')
      await expect(page.getByRole('log').getByText(/换货已完成.*REPLACE5001/)).toBeVisible()
      await expect(page.getByRole('log').getByRole('button', { name: `查看工单 ${number}` })).toBeVisible()
    } else {
      await expect(customerCase.getByText('退货已验收', { exact: true })).toBeVisible({ timeout: 15000 })
      await expect(staffCase.getByRole('button', { name: '审批退款金额' })).toBeVisible()
    }
  } finally { await ops.close() }
})
}

test('a refund ticket opened from an action card refreshes after staff review', async ({ page, browser }) => {
  test.setTimeout(60_000)
  const ops = await browser.newContext()
  try {
    const admin = await ops.newPage()
    await login(admin, 'admin')
    async function post(path: string, data: object, method = 'POST') {
      const csrf = await admin.request.get('/api/v1/auth/csrf')
      const response = await admin.request.fetch(`/api/v1${path}`, {
        data, method, headers: { 'X-CSRF-Token': (await csrf.json()).csrf_token },
      })
      expect(response.ok()).toBeTruthy()
      return response.json()
    }
    const buyers = await (await admin.request.get('/api/v1/admin/customers')).json()
    const catalog = await (await admin.request.get('/api/v1/admin/products?status=active')).json()
    const buyer = buyers.items.find((entry: { login_name: string }) => entry.login_name === 'customer2')
    const purchase = await post('/admin/orders', { customer_id: buyer.id, items: [{ product_id: catalog.items[0].id, quantity: 1 }] })
    await post(`/admin/orders/${purchase.id}/shipment`, {
      carrier: '商家快递', tracking_no: `RFUND${Date.now()}`, status: 'delivered', delivered_at: new Date().toISOString(),
    }, 'PUT')

    await login(page, 'customer2')
    await page.getByRole('link', { name: '在线客服' }).first().click()
    const chat = page.getByRole('log', { name: '对话消息' })
    async function ask(text: string) {
      await page.getByLabel('客服消息').fill(text)
      await page.getByRole('button', { name: '发送', exact: true }).click()
    }
    await ask('我要退款')
    await ask(purchase.order_no)
    await expect(chat.getByText(/发起退款申请/)).toBeVisible()
    await chat.getByRole('button', { name: '确认退款', exact: true }).click()
    await expect(chat.getByText(/退款申请已提交/)).toBeVisible()
    const card = chat.getByRole('button', { name: /^查看工单 TK/ })
    await expect(card).toHaveCount(1)
    const number = (await card.getAttribute('aria-label'))!.replace('查看工单 ', '')
    await card.click()
    const customerCase = page.getByRole('region', { name: '顾客工单详情' })
    await expect(customerCase.getByText('待审核', { exact: true })).toBeVisible()

    const detail = await (await admin.request.get(`/api/v1/staff/tickets/${number}`)).json()
    await post(`/staff/tickets/${number}/return-actions`, {
      action: 'approve_return', request_id: crypto.randomUUID(), expected_version: detail.return_case.version,
    })
    await expect(customerCase.getByText('已批准，等待寄回', { exact: true })).toBeVisible({ timeout: 20_000 })
    await expect(customerCase.getByLabel('寄回运单号')).toBeVisible()
  } finally { await ops.close() }
})
