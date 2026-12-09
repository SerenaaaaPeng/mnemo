// 生成 README 用的界面截图：注册 -> 提问 -> 等图表出现 -> 截图
// 用法：npm run screenshot（需三个服务已启动）

import { chromium } from 'playwright'

const BASE = process.env.BASE_URL || 'http://localhost:5173'
const OUT = process.env.OUT || '../docs/screenshot.png'

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1280, height: 820 } })

try {
  await page.goto(BASE)
  await page.getByRole('button', { name: '去注册' }).click()

  const email = `shot_${Date.now()}@test.com`
  await page.getByPlaceholder('邮箱').fill(email)
  await page.getByPlaceholder('密码（至少 6 位）').fill('pass1234')
  await page.getByRole('button', { name: '注册', exact: true }).click()

  const input = page.getByPlaceholder(/例如：用 Python/)
  await input.waitFor()
  await input.fill('用 Python 画出 y=x^2 并保存为 chart.png')
  await page.getByRole('button', { name: '发送' }).click()

  await page.locator('img.artifact').first().waitFor({ timeout: 90_000 })
  await page.waitForTimeout(1500)
  await page.screenshot({ path: OUT })
  console.log(`saved ${OUT}`)
} finally {
  await browser.close()
}
