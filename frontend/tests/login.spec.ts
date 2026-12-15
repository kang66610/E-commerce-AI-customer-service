import { expect, test } from '@playwright/test'

const roles = [
  { account: 'customer1', path: '/', heading: /有什么可以帮你/ },
  { account: 'staff1', path: '/staff', heading: '客服工作台' },
  { account: 'admin', path: '/admin', heading: '商品管理' },
]

for (const role of roles) {
  test(`${role.account} can sign in, refresh, and sign out`, async ({ page }) => {
    await page.goto('/login')
    await expect(page.getByRole('heading', { name: '欢迎回来' })).toBeVisible()
    await expect(page.getByRole('main')).not.toContainText(/演示账号|DemoShop!2026/)
    await page.getByLabel('账号').fill(role.account)
    await page.getByLabel('密码').fill(process.env.DEMO_PASSWORD ?? 'DemoShop!2026')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page).toHaveURL(new RegExp(`${role.path}$`))
    await expect(page.getByRole('heading', { name: role.heading })).toBeVisible()
    await page.reload()
    await expect(page.getByRole('heading', { name: role.heading })).toBeVisible()

    if (role.account === 'customer1') {
      await expect(page.locator('.store-footer')).not.toContainText(/演示店铺|演示系统|非真实交易/)
      await page.getByRole('link', { name: '我的订单' }).first().click()
      await expect(page.getByRole('heading', { name: '我的订单' })).toBeVisible()
      await page.getByRole('textbox', { name: '搜索订单' }).fill('ORD001')
      await page.getByRole('button', { name: '搜索', exact: true }).click()
      await page.getByRole('button', { name: '查询 ORD001 物流' }).click()
      await expect(page.getByText('千姬快运')).toBeVisible()
      await page.goto('/admin')
      await expect(page).toHaveURL(/\/$/)
    }

    await page.getByRole('button', { name: '退出登录' }).click()
    await expect(page).toHaveURL(/\/login$/)
    await page.goto(role.account === 'customer1' ? '/customer' : role.path)
    await expect(page).toHaveURL(/\/login$/)
  })
}
