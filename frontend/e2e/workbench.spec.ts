import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

const HERE = path.dirname(fileURLToPath(import.meta.url))

const INPUT = /例如：用 Python/

async function register(page: Page): Promise<string> {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Agent 工作台' })).toBeVisible()
  await page.getByRole('button', { name: '去注册' }).click()

  const email = `e2e_${Date.now()}_${Math.floor(Math.random() * 1000)}@test.com`
  await page.getByPlaceholder('邮箱').fill(email)
  await page.getByPlaceholder('密码（至少 6 位）').fill('pass1234')
  await page.getByRole('button', { name: '注册', exact: true }).click()

  await expect(page.getByPlaceholder(INPUT)).toBeVisible()
  return email
}

async function ask(page: Page, text: string): Promise<void> {
  await page.getByPlaceholder(INPUT).fill(text)
  await page.getByRole('button', { name: '发送' }).click()
}

test('注册后完成一次工具调用', async ({ page }) => {
  await register(page)
  await ask(page, '计算 12*12 是多少')

  await expect(page.locator('.answer')).toContainText('144', { timeout: 40_000 })
  await expect(page.locator('.row.tool')).toContainText('calculator')
  await expect(page.locator('.run-item').first()).toContainText('计算 12*12')
})

test('上传文档后带引用回答', async ({ page }) => {
  await register(page)

  const fixture = path.resolve(HERE, '../../backend/tests/fixtures/benchmark_corpus.md')
  await page.locator('input[type=file]').setInputFiles(fixture)
  await expect(
    page.locator('.chip').filter({ hasText: 'benchmark_corpus.md' }),
  ).toBeVisible({ timeout: 40_000 })

  await ask(page, '影像组学模型的 AUC 是多少？请标注引用。')
  await expect(page.locator('.answer')).toContainText('0.87', { timeout: 40_000 })
  await expect(page.locator('.answer')).toContainText('[1]')
})

test('沙箱执行并渲染图表', async ({ page }) => {
  await register(page)
  await ask(page, '用 Python 画出 y=x^2 并保存为 chart.png')

  await expect(page.locator('img.artifact')).toBeVisible({ timeout: 60_000 })
})

test('刷新后从历史会话回放', async ({ page }) => {
  await register(page)
  await ask(page, '计算 7*8 是多少')
  await expect(page.locator('.answer')).toContainText('56', { timeout: 40_000 })

  await page.reload()
  await expect(page.getByPlaceholder(INPUT)).toBeVisible()

  const firstRun = page.locator('.run-item').first()
  await expect(firstRun).toContainText('计算 7*8')
  await firstRun.click()

  await expect(page.locator('.answer')).toContainText('56', { timeout: 30_000 })
  await expect(page.locator('.row.finish')).toBeVisible()
})
