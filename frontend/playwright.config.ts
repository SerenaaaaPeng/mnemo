import { defineConfig } from '@playwright/test'

// 前置条件：Python Agent (8000)、BFF (8080)、前端 (5173) 已启动。
// 后续接 CI 时在这里加 webServer 自动拉起三个服务。
export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
})
