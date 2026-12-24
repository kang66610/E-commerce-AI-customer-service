import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, account: string) {
  await page.goto('/login')
  await page.getByLabel('账号').fill(account)
  await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
  await page.getByRole('button', { name: '登录', exact: true }).click()
}

test('customer feedback reaches a reviewed and replayed knowledge case', async ({ page, browser }) => {
  test.setTimeout(60000)
  await login(page, 'customer1')
  await page.getByRole('link', { name: '在线客服' }).first().click()
  await page.getByLabel('客服消息').fill('七天无理由从哪天开始算？')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  const chat = page.getByRole('log')
  await expect(chat.getByText(/签收后 7 天内/)).toBeVisible({ timeout: 12000 })
  await chat.getByRole('button', { name: '未解决', exact: true }).click()
  await expect(chat.getByRole('button', { name: /✓ 未解决/ })).toBeVisible()
  await page.reload()
  await expect(chat.getByRole('button', { name: /✓ 未解决/ })).toBeVisible()
  const admin = await browser.newPage()
  try {
    await login(admin, 'admin')
    await admin.getByRole('link', { name: '客服质量' }).click()
    await admin.getByLabel('回合筛选').selectOption('issues')
    await expect(admin.getByText('顾客未解决')).toBeVisible()
    const topology = admin.getByRole('region', {name: '多智能体执行拓扑'})
    await expect(topology.getByText('知识检索', {exact: true})).toBeVisible()
    await expect(admin.locator('.stage').getByText('知识检索', {exact: true})).toBeVisible()
    await admin.getByLabel('预期文章键').fill('return-policy')
    await admin.getByRole('button', { name: '保存并回归' }).click()
    await expect(admin.getByRole('status').filter({hasText: /回归通过.*return-policy/})).toBeVisible({timeout: 15000})
    await admin.getByLabel('回合筛选').selectOption('cases')
    await expect(admin.getByRole('button', {name: '重跑已存样本'})).toBeEnabled()
  } finally { await admin.close() }
})
