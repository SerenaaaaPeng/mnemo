// BFF 的核心职责：鉴权、归属校验、SSE 转发。
// 浏览器只认识 BFF，Python Agent 服务只信任 BFF 传来的 X-User-Id。
import type { FastifyInstance, FastifyRequest } from 'fastify'
import { db } from './db.js'
import { authenticate } from './auth.js'

const AGENT_URL = process.env.AGENT_SERVICE_URL || 'http://127.0.0.1:8000'

function ownsRun(userId: string, runId: string): boolean {
  return Boolean(
    db.prepare('SELECT 1 FROM runs WHERE run_id = ? AND user_id = ?').get(runId, userId),
  )
}

function agentHeaders(request: FastifyRequest, json = false): Record<string, string> {
  const headers: Record<string, string> = { 'x-user-id': request.user?.id ?? '' }
  if (json) headers['content-type'] = 'application/json'
  return headers
}

export async function registerProxyRoutes(app: FastifyInstance): Promise<void> {
  // 创建任务：转发给 Python 服务，同时记录 Run 归属
  app.post('/api/tasks', { preHandler: authenticate }, async (request, reply) => {
    const body = request.body as { message?: unknown }
    if (typeof body?.message !== 'string' || body.message.trim() === '') {
      return reply.code(400).send({
        error: { code: 'INVALID_INPUT', message: 'message 不能为空' },
      })
    }

    let upstream: Response
    try {
      upstream = await fetch(`${AGENT_URL}/api/tasks`, {
        method: 'POST',
        headers: agentHeaders(request, true),
        body: JSON.stringify({ message: body.message }),
        signal: AbortSignal.timeout(15000),
      })
    } catch {
      return reply.code(502).send({
        error: { code: 'AGENT_UNAVAILABLE', message: 'Agent 服务不可用' },
      })
    }
    if (!upstream.ok) {
      return reply.code(502).send({
        error: { code: 'AGENT_ERROR', message: `Agent 服务返回 ${upstream.status}` },
      })
    }

    const data = (await upstream.json()) as { run_id: string }
    db.prepare(
      'INSERT INTO runs (run_id, user_id, title, created_at) VALUES (?, ?, ?, ?)',
    ).run(data.run_id, request.user!.id, body.message.slice(0, 100), Date.now())
    return reply.code(201).send(data)
  })

  // 我的会话列表
  app.get('/api/runs', { preHandler: authenticate }, async (request) => {
    const rows = db
      .prepare(
        'SELECT run_id, title, created_at FROM runs WHERE user_id = ? ORDER BY created_at DESC LIMIT 50',
      )
      .all(request.user!.id)
    return { runs: rows }
  })

  // 回放历史事件
  app.get('/api/runs/:runId', { preHandler: authenticate }, async (request, reply) => {
    const { runId } = request.params as { runId: string }
    if (!ownsRun(request.user!.id, runId)) {
      return reply.code(404).send({ error: { code: 'NOT_FOUND', message: 'run 不存在' } })
    }
    const upstream = await fetch(`${AGENT_URL}/api/runs/${runId}`, {
      headers: agentHeaders(request),
      signal: AbortSignal.timeout(10000),
    })
    if (!upstream.ok) {
      return reply.code(502).send({ error: { code: 'AGENT_ERROR', message: '读取失败' } })
    }
    return reply.send(await upstream.json())
  })

  // SSE 转发：BFF 是唯一对浏览器开放的入口
  app.get(
    '/api/runs/:runId/stream',
    { preHandler: authenticate },
    async (request, reply) => {
      const { runId } = request.params as { runId: string }
      if (!ownsRun(request.user!.id, runId)) {
        return reply.code(404).send({ error: { code: 'NOT_FOUND', message: 'run 不存在' } })
      }

      const controller = new AbortController()
      let upstream: Response
      try {
        upstream = await fetch(`${AGENT_URL}/api/runs/${runId}/stream`, {
          headers: agentHeaders(request),
          signal: controller.signal,
        })
      } catch {
        return reply.code(502).send({
          error: { code: 'AGENT_UNAVAILABLE', message: 'Agent 服务不可用' },
        })
      }
      if (!upstream.ok || !upstream.body) {
        return reply.code(502).send({ error: { code: 'AGENT_ERROR', message: '拉流失败' } })
      }

      // 接管原始响应，自己写 SSE
      reply.hijack()
      reply.raw.writeHead(200, {
        'Content-Type': 'text/event-stream; charset=utf-8',
        'Cache-Control': 'no-cache, no-transform',
        Connection: 'keep-alive',
        'X-Accel-Buffering': 'no',
        'Access-Control-Allow-Origin': request.headers.origin ?? '*',
        'Access-Control-Allow-Credentials': 'true',
      })

      const reader = upstream.body.getReader()
      request.raw.on('close', () => {
        controller.abort()
        reader.cancel().catch(() => {})
      })

      try {
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          reply.raw.write(Buffer.from(value))
        }
      } catch {
        // 客户端断开属于正常情况
      } finally {
        reply.raw.end()
      }
    },
  )

  // 知识库：文档上传（multipart 转发）
  app.post('/api/kb/documents', { preHandler: authenticate }, async (request, reply) => {
    const file = await request.file()
    if (!file) {
      return reply.code(400).send({ error: { code: 'INVALID_INPUT', message: '缺少文件' } })
    }
    const buffer = await file.toBuffer()
    const form = new FormData()
    form.append('file', new Blob([new Uint8Array(buffer)]), file.filename)

    let upstream: Response
    try {
      upstream = await fetch(`${AGENT_URL}/api/kb/documents`, {
        method: 'POST',
        headers: { 'x-user-id': request.user!.id },
        body: form,
        signal: AbortSignal.timeout(120000), // 解析 + 向量化可能较慢
      })
    } catch {
      return reply.code(502).send({
        error: { code: 'AGENT_UNAVAILABLE', message: 'Agent 服务不可用' },
      })
    }
    const data = (await upstream.json().catch(() => ({}))) as { detail?: string }
    if (!upstream.ok) {
      return reply.code(upstream.status).send({
        error: { code: 'KB_ERROR', message: data.detail ?? '上传失败' },
      })
    }
    return reply.code(201).send(data)
  })

  // 知识库：文档列表
  app.get('/api/kb/documents', { preHandler: authenticate }, async (request, reply) => {
    const upstream = await fetch(`${AGENT_URL}/api/kb/documents`, {
      headers: agentHeaders(request),
      signal: AbortSignal.timeout(10000),
    })
    if (!upstream.ok) {
      return reply.code(502).send({ error: { code: 'AGENT_ERROR', message: '读取失败' } })
    }
    return reply.send(await upstream.json())
  })

  // 知识库：删除文档
  app.delete(
    '/api/kb/documents/:docId',
    { preHandler: authenticate },
    async (request, reply) => {
      const { docId } = request.params as { docId: string }
      const upstream = await fetch(
        `${AGENT_URL}/api/kb/documents/${encodeURIComponent(docId)}`,
        { method: 'DELETE', headers: agentHeaders(request), signal: AbortSignal.timeout(10000) },
      )
      if (!upstream.ok) {
        return reply.code(upstream.status).send({
          error: { code: 'NOT_FOUND', message: '文档不存在' },
        })
      }
      return reply.send(await upstream.json())
    },
  )

  // 任务附件：挂载到该 run 的工作区
  app.post(
    '/api/runs/:runId/files',
    { preHandler: authenticate },
    async (request, reply) => {
      const { runId } = request.params as { runId: string }
      if (!ownsRun(request.user!.id, runId)) {
        return reply.code(404).send({ error: { code: 'NOT_FOUND', message: 'run 不存在' } })
      }
      const file = await request.file()
      if (!file) {
        return reply.code(400).send({ error: { code: 'INVALID_INPUT', message: '缺少文件' } })
      }
      const buffer = await file.toBuffer()
      const form = new FormData()
      form.append('file', new Blob([new Uint8Array(buffer)]), file.filename)

      let upstream: Response
      try {
        upstream = await fetch(`${AGENT_URL}/api/runs/${runId}/files`, {
          method: 'POST',
          headers: { 'x-user-id': request.user!.id },
          body: form,
          signal: AbortSignal.timeout(120000),
        })
      } catch {
        return reply.code(502).send({
          error: { code: 'AGENT_UNAVAILABLE', message: 'Agent 服务不可用' },
        })
      }
      const data = (await upstream.json().catch(() => ({}))) as { detail?: string }
      if (!upstream.ok) {
        return reply.code(upstream.status).send({
          error: { code: 'UPLOAD_FAILED', message: data.detail ?? '上传失败' },
        })
      }
      return reply.code(201).send(data)
    },
  )

  // 沙箱产物（图片）
  app.get(
    '/api/runs/:runId/files/:filename',
    { preHandler: authenticate },
    async (request, reply) => {
      const { runId, filename } = request.params as { runId: string; filename: string }
      if (!ownsRun(request.user!.id, runId)) {
        return reply.code(404).send({ error: { code: 'NOT_FOUND', message: 'run 不存在' } })
      }
      const upstream = await fetch(
        `${AGENT_URL}/api/runs/${runId}/files/${encodeURIComponent(filename)}`,
        { headers: agentHeaders(request), signal: AbortSignal.timeout(10000) },
      )
      if (!upstream.ok) {
        return reply.code(404).send({ error: { code: 'NOT_FOUND', message: '文件不存在' } })
      }
      const buffer = Buffer.from(await upstream.arrayBuffer())
      return reply
        .header('Content-Type', upstream.headers.get('content-type') ?? 'application/octet-stream')
        .header('Cache-Control', 'private, max-age=300')
        .send(buffer)
    },
  )
}
