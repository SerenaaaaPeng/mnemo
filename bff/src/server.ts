// BFF 入口：认证、限流、代理、健康检查。
import { existsSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import cors from '@fastify/cors'
import multipart from '@fastify/multipart'
import rateLimit from '@fastify/rate-limit'
import Fastify from 'fastify'
import { registerAuthRoutes } from './auth.js'
import { registerProxyRoutes } from './proxy.js'

const here = dirname(fileURLToPath(import.meta.url))
const envFile = resolve(here, '../.env')
if (existsSync(envFile)) process.loadEnvFile(envFile)

const AGENT_URL = process.env.AGENT_SERVICE_URL || 'http://127.0.0.1:8000'
const PORT = Number(process.env.PORT ?? 8080)

const app = Fastify({
  logger: {
    level: process.env.LOG_LEVEL ?? 'info',
  },
})

await app.register(cors, {
  origin: ['http://localhost:5173', 'http://127.0.0.1:5173'],
  credentials: true,
})

// 文档上传：单文件 20 MB，和 Python 服务的限制保持一致
await app.register(multipart, {
  limits: { fileSize: 20 * 1024 * 1024, files: 1 },
})

// 全局限流，防止前端被刷爆（LLM 调用很贵）
await app.register(rateLimit, {
  max: 120,
  timeWindow: '1 minute',
  errorResponseBuilder: () => ({
    error: { code: 'RATE_LIMITED', message: '请求过于频繁，请稍后再试' },
  }),
})

// 统一错误格式，前端只需要处理一种形状
app.setErrorHandler((error, _request, reply) => {
  app.log.error(error)
  const err = error as { statusCode?: number; message?: string }
  const status = err.statusCode ?? 500
  reply.code(status).send({
    error: {
      code: status === 500 ? 'INTERNAL' : 'REQUEST_ERROR',
      message: status === 500 ? '服务器内部错误' : (err.message ?? '请求错误'),
    },
  })
})

app.get('/health', async () => {
  let agent: 'ok' | 'down' = 'down'
  try {
    const res = await fetch(`${AGENT_URL}/health`, { signal: AbortSignal.timeout(1500) })
    if (res.ok) agent = 'ok'
  } catch {
    agent = 'down'
  }
  return { status: 'ok', agent }
})

await registerAuthRoutes(app)
await registerProxyRoutes(app)

const shutdown = async (signal: string) => {
  app.log.info(`收到 ${signal}，正在关闭`)
  await app.close()
  process.exit(0)
}
process.on('SIGINT', () => void shutdown('SIGINT'))
process.on('SIGTERM', () => void shutdown('SIGTERM'))

await app.listen({ port: PORT, host: '127.0.0.1' })
