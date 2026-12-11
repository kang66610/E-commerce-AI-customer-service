import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, account: string) {
  await page.goto('/login')
  await page.getByLabel('账号').fill(account)
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login$/)
}

test('administrator updates catalog and fulfillment, then customer checks the order', async ({ page, browser }) => {
  const code = Date.now().toString(36)
  const product = `苔青便携键盘 ${code}`
  await login(page, 'admin')
  await page.getByRole('button', { name: '新建商品' }).click()
  await page.getByLabel('SKU', { exact: true }).fill(`QJ-${code}`)
  await page.getByLabel('商品名称').fill(product)
  await page.getByLabel('品类', { exact: true }).fill('键盘')
  await page.getByLabel('售价（元）').fill('249.5')
  await page.getByLabel('库存', { exact: true }).fill('17')
  await page.getByRole('button', { name: '保存商品' }).click()
  await expect(page.getByText('商品已创建。')).toBeVisible()
  await page.getByPlaceholder('搜索商品名称、SKU 或品类').fill(product)
  await page.getByRole('button', { name: '搜索', exact: true }).click()
  await expect(page.getByRole('button', { name: `编辑 ${product}` })).toBeVisible()
  await page.getByRole('button', { name: `编辑 ${product}` }).click()
  await page.getByLabel('售价（元）').fill('239.5')
  await page.getByRole('button', { name: '保存商品' }).click()
  await expect(page.getByText('商品已更新。')).toBeVisible()

  await page.getByRole('link', { name: '订单与物流' }).click()
  await page.getByRole('button', { name: '新建订单' }).click()
  await expect(page.getByRole('option', { name: /customer1/ })).toHaveCount(1)
  const buyer = await page.getByRole('option', { name: /customer1/ }).getAttribute('value')
  const item = await page.getByRole('option', { name: new RegExp(product) }).getAttribute('value')
  await page.getByRole('combobox', { name: '顾客', exact: true }).selectOption(buyer!)
  await page.getByRole('combobox', { name: '商品', exact: true }).selectOption(item!)
  await page.getByLabel('数量', { exact: true }).fill('2')
  await page.getByRole('button', { name: '保存订单' }).click()
  const detail = page.getByRole('region', { name: '订单详情' })
  await expect(detail.getByRole('heading', { name: /^ORD/ })).toBeVisible()
  const orderNo = (await detail.getByRole('heading', { name: /^ORD/ }).textContent())!
  const trackingNo = `QJ-${code.toUpperCase()}-Y`
  await detail.getByLabel('承运商').fill('云途配送')
  await detail.getByLabel('运单号').fill(trackingNo)
  await detail.getByRole('combobox', { name: '物流状态', exact: true }).selectOption('in_transit')
  await detail.getByLabel('最新节点').fill('佛山配送站')
  await detail.getByRole('button', { name: '保存物流' }).click()
  await expect(page.getByText('物流信息已更新。')).toBeVisible()

  const context = await browser.newContext({ viewport: { width: 390, height: 844 } })
  try {
    const customer = await context.newPage()
    await login(customer, 'customer1')
    await customer.getByRole('link', { name: '我的订单' }).first().click()
    await customer.getByLabel('搜索订单').fill(orderNo)
    await customer.getByRole('button', { name: '搜索', exact: true }).click()
    await customer.getByRole('button', { name: `查询 ${orderNo} 物流` }).click()
    await expect(customer.getByText(trackingNo, { exact: true })).toBeVisible()
    await expect(customer.getByText('佛山配送站', { exact: true })).toBeVisible()
    await customer.getByRole('link', { name: '商品目录' }).click()
    await customer.getByLabel('搜索商品').fill(product)
    await customer.getByRole('button', { name: '搜索', exact: true }).click()
    await expect(customer.getByRole('heading', { name: product })).toBeVisible()
    await expect(customer.getByText('¥239.50', { exact: true })).toBeVisible()
    expect(await customer.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  } finally { await context.close() }
})

test('draft stays private and publication replaces the FAQ shown to a customer', async ({ page, browser }) => {
  const stamp = Date.now().toString(36)
  const key = `shipping-${stamp}`
  const alias = `配送时段${stamp}`
  const title = `配送时段安排 ${stamp}`
  await login(page, 'admin')
  await page.getByRole('link', { name: 'FAQ 与政策' }).click()
  await page.getByRole('button', { name: '新建条目' }).click()
  await page.getByLabel('条目编号').fill(key)
  await page.getByLabel('内容主题').selectOption('delivery')
  await page.getByRole('button', { name: '创建条目' }).click()
  await page.getByLabel('标题').fill(title)
  await page.getByLabel('正文').fill('工作日 18 点前提交的订单将进入当天发货队列。')
  await page.getByLabel('检索别名').fill(alias)
  await page.getByRole('button', { name: '保存草稿' }).click()
  await expect(page.getByText('v1 草稿已保存。')).toBeVisible()

  const context = await browser.newContext()
  try {
    const customer = await context.newPage()
    await login(customer, 'customer1')
    await customer.getByRole('link', { name: '帮助中心', exact: true }).first().click()
    await customer.getByLabel('搜索帮助').fill(alias)
    await customer.getByRole('button', { name: '搜索', exact: true }).click()
    await expect(customer.getByText('暂无匹配帮助内容。')).toBeVisible()

    await page.getByRole('button', { name: '发布版本' }).click()
    await page.getByRole('button', { name: '确认发布' }).click()
    await expect(page.getByText('v1 已发布。')).toBeVisible()
    await customer.getByRole('button', { name: '搜索', exact: true }).click()
    await expect(customer.getByText(/18 点前提交/)).toBeVisible()

    await page.getByRole('button', { name: '新版本' }).click()
    await page.getByLabel('正文').fill('工作日 16 点前提交的订单将进入当天发货队列。')
    await page.getByRole('button', { name: '保存草稿' }).click()
    await page.getByRole('button', { name: '发布版本' }).click()
    await page.getByRole('button', { name: '确认发布' }).click()
    await expect(page.getByRole('button', { name: 'v1 · 历史' })).toBeVisible()
    await customer.getByRole('button', { name: '搜索', exact: true }).click()
    await expect(customer.getByText(/16 点前提交/)).toBeVisible()
    await expect(customer.getByText(/18 点前提交/)).toHaveCount(0)
  } finally { await context.close() }
})
