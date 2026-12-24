import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'

test('the admin dashboard refreshes live numbers and exports the filtered report', async ({ page }) => {
  test.setTimeout(60_000)
  await page.goto('/login')
  await page.getByLabel('账号').fill('admin')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '数据看板' }).click()
  await expect(page.getByRole('heading', { name: '经营数据看板' })).toBeVisible()
  const ready = page.waitForResponse(response => {
    const url = new URL(response.url())
    if (!url.pathname.endsWith('/admin/analytics') || !response.ok()) return false
    const { start, end } = Object.fromEntries(url.searchParams)
    return Date.parse(end) - Date.parse(start) === 6 * 86400000
  })
  await page.getByRole('button', { name: '近 7 天' }).click()
  const { summary } = await (await ready).json()
  await expect(page.getByRole('heading', { name: '经营趋势' })).toBeVisible()
  const ordersMetric = page.locator('article').filter({ has: page.getByText('订单数', { exact: true }) })
  await expect(ordersMetric.locator('strong')).toHaveText(summary.orders.toLocaleString('zh-CN'))

  const customers = await (await page.request.get('/api/v1/admin/customers')).json()
  const products = await (await page.request.get('/api/v1/admin/products?status=active')).json()
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  const response = await page.request.post('/api/v1/admin/orders', {
    headers: { 'X-CSRF-Token': csrf.csrf_token },
    data: { customer_id: customers.items[0].id, items: [{ product_id: products.items[0].id, quantity: 1 }] },
  })
  expect(response.status()).toBe(201)
  await expect(ordersMetric.locator('strong')).toHaveText((summary.orders + 1).toLocaleString('zh-CN'), { timeout: 20000 })

  const pending = page.waitForEvent('download')
  await page.getByRole('link', { name: '下载 CSV 报表' }).click()
  const download = await pending
  expect(download.suggestedFilename()).toMatch(/^qianji-.+\.csv$/)
  const report = await readFile((await download.path())!, 'utf-8')
  expect(report).toContain('订单金额（元）')
  expect(report).toContain('人工首响 P95')

  await page.getByLabel('起始日期').fill('2026-01-01')
  await page.getByLabel('结束日期').fill('2026-05-01')
  await page.getByRole('button', { name: '应用', exact: true }).click()
  await expect(page.getByRole('alert').filter({ hasText: '跨度最多 90 天' })).toBeVisible()
})

test('the dashboard switches between trend and distribution chart types', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('账号').fill('admin')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '数据看板' }).click()
  const trend = page.getByRole('region', { name: '经营趋势' })
  await expect(trend.getByRole('button', { name: '折线图' })).toHaveAttribute('aria-pressed', 'true')
  await expect(trend.locator('canvas')).toBeVisible()
  const points = trend.getByRole('button', { name: /^\d{4}-\d{2}-\d{2} 订单 / })
  await expect(points.first()).toHaveCSS('backdrop-filter', 'none')
  await points.first().focus()
  await page.keyboard.press('ArrowRight')
  await expect(points.nth(1)).toBeFocused()
  const chosenDay = (await points.nth(1).getAttribute('aria-label'))!.slice(0, 10)
  await expect(trend.getByText(new RegExp(`^${chosenDay} · 订单`))).toBeVisible()
  await trend.getByRole('button', { name: '柱状图' }).click()
  await expect(trend.getByRole('button', { name: '柱状图' })).toHaveAttribute('aria-pressed', 'true')
  await expect(trend.locator('canvas')).toHaveCount(0)
  await expect(points.nth(1)).toBeVisible()

  const orders = page.getByRole('region', { name: '订单状态', exact: true })
  await expect(orders.getByRole('img', { name: /订单状态占比/ })).toBeVisible()
  await expect(orders.getByText(/\d+\.\d%/).first()).toBeVisible()
  await page.getByRole('button', { name: '条形图', exact: true }).click()
  await expect(orders.getByRole('img')).toHaveCount(0)
  await expect(orders.getByText('已送达', { exact: true })).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '环形图', exact: true }).click()
  await expect(orders.getByRole('img', { name: /订单状态占比/ })).toBeVisible()
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)

  await page.getByLabel('起始日期').fill('2000-01-01')
  await page.getByLabel('结束日期').fill('2000-01-01')
  await page.getByRole('button', { name: '应用', exact: true }).click()
  await expect(trend.getByText('所选日期内暂无订单数据。')).toBeVisible()
  await expect(orders.getByText('暂无记录。')).toBeVisible()
})

test('hovering a ring segment enlarges it and shows the corresponding status and share', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('账号').fill('admin')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '数据看板' }).click()
  const orders = page.getByRole('region', { name: '订单状态', exact: true })
  const ring = orders.getByRole('img', { name: /订单状态占比/ })
  await ring.scrollIntoViewIfNeeded()
  const report = (await page.getByRole('link', { name: '下载 CSV 报表' }).getAttribute('href'))!
  const { breakdown } = await (await page.request.get(report.replace('/report?', '?'))).json()
  const segments = breakdown.orders.filter((item: { count: number }) => item.count > 0)
  const total = segments.reduce((sum: number, item: { count: number }) => sum + item.count, 0)
  const percentage = new Intl.NumberFormat('zh-CN', { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
  const box = (await ring.boundingBox())!
  const center = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
  const radius = box.width * .41
  const tooltip = orders.getByRole('tooltip')
  let count = 0
  for (const segment of segments.slice(0, 2)) {
    const angle = ((count + segment.count / 2) / total) * Math.PI * 2
    await page.mouse.move(center.x + Math.sin(angle) * radius, center.y - Math.cos(angle) * radius)
    await expect(tooltip).toContainText(segment.label)
    await expect(tooltip).toContainText(percentage.format(segment.count / total))
    await expect(ring.locator('.distribution-ring-highlight')).toHaveCSS('transform', /matrix\(1\.0[6789]/)
    count += segment.count
  }
  await page.mouse.move(center.x, center.y)
  await expect(tooltip).toBeHidden()
  const legendItem = orders.getByRole('listitem').filter({ hasText: segments[0].label })
  await legendItem.focus()
  await expect(tooltip).toContainText(segments[0].label)
  await page.keyboard.press('Tab')
  await expect(tooltip).toContainText(segments[1].label)
})

test('dashboard motion provides hover feedback and respects reduced motion', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('账号').fill('admin')
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.getByRole('link', { name: '数据看板' }).click()
  const metric = page.locator('article').filter({ has: page.getByText('订单数', { exact: true }) })
  await metric.hover()
  await expect(metric).toHaveCSS('translate', '0px -3px')
  const trendMode = page.getByRole('button', { name: '柱状图', exact: true })
  await trendMode.hover()
  await expect(trendMode).toHaveCSS('translate', '0px -1px')
  await trendMode.click()
  const plot = page.locator('.analytics-plot')
  await expect(plot).toHaveCSS('animation-name', /analytics-chart-enter/)

  await page.emulateMedia({ reducedMotion: 'reduce' })
  await trendMode.hover()
  await expect(trendMode).toHaveCSS('translate', 'none')
  await metric.hover()
  await expect(metric).toHaveCSS('translate', 'none')
  await expect(plot).toHaveCSS('animation-name', 'none')
})
