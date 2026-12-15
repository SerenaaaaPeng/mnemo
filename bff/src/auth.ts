// 认证：注册、登录、JWT 校验。
// 密码用 node:crypto 的 scrypt 加盐哈希，不引入原生依赖。
import { randomBytes, randomUUID, scryptSync, timingSafeEqual } from 'node:crypto'
import type { FastifyInstance, FastifyReply, FastifyRequest } from 'fastify'
import jwt from 'jsonwebtoken'
import { z } from 'zod'
import { db, type UserRow } from './db.js'
import type { AuthUser } from './types.js'

const SECRET = process.env.JWT_SECRET
if (!SECRET) {
  throw new Error('JWT_SECRET 未配置：请复制 bff/.env.example 为 bff/.env 并设置随机密钥')
}
const JWT_SECRET: string = SECRET
const TOKEN_TTL = '7d'

const credentials = z.object({
  email: z
    .string()
    .min(5)
    .max(120)
    .regex(/^[^@\s]+@[^@\s]+\.[^@\s]+$/, '邮箱格式不正确'),
  password: z.string().min(6, '密码至少 6 位').max(72),
})

function hashPassword(password: string, salt: string): string {
  return scryptSync(password, salt, 64).toString('hex')
}

function verifyPassword(password: string, user: UserRow): boolean {
  const expected = Buffer.from(user.password_hash, 'hex')
  const actual = Buffer.from(hashPassword(password, user.salt), 'hex')
  return expected.length === actual.length && timingSafeEqual(expected, actual)
}

function signToken(user: AuthUser): string {
  return jwt.sign({ sub: user.id, email: user.email }, JWT_SECRET, {
    expiresIn: TOKEN_TTL,
  })
}

export function verifyToken(token: string): AuthUser | null {
  try {
    const payload = jwt.verify(token, JWT_SECRET) as jwt.JwtPayload
    if (typeof payload.sub !== 'string') return null
    return { id: payload.sub, email: String(payload.email ?? '') }
  } catch {
    return null
  }
}

/** 路由前置钩子：没有合法 Bearer token 直接 401。 */
export async function authenticate(
  request: FastifyRequest,
  reply: FastifyReply,
): Promise<void> {
  const header = request.headers.authorization
  if (!header?.startsWith('Bearer ')) {
    reply.code(401).send({ error: { code: 'UNAUTHORIZED', message: '请先登录' } })
    return
  }
  const user = verifyToken(header.slice(7))
  if (!user) {
    reply.code(401).send({ error: { code: 'UNAUTHORIZED', message: '登录已失效' } })
    return
  }
  request.user = user
}

export async function registerAuthRoutes(app: FastifyInstance): Promise<void> {
  app.post('/api/auth/register', async (request, reply) => {
    const parsed = credentials.safeParse(request.body)
    if (!parsed.success) {
      return reply.code(400).send({
        error: { code: 'INVALID_INPUT', message: parsed.error.issues[0]?.message ?? '参数错误' },
      })
    }
    const email = parsed.data.email.toLowerCase()

    const exists = db.prepare('SELECT id FROM users WHERE email = ?').get(email)
    if (exists) {
      return reply.code(409).send({ error: { code: 'EMAIL_TAKEN', message: '邮箱已注册' } })
    }

    const salt = randomBytes(16).toString('hex')
    const user: UserRow = {
      id: randomUUID(),
      email,
      password_hash: hashPassword(parsed.data.password, salt),
      salt,
      created_at: Date.now(),
    }
    try {
      db.prepare(
        'INSERT INTO users (id, email, password_hash, salt, created_at) VALUES (?, ?, ?, ?, ?)',
      ).run(user.id, user.email, user.password_hash, user.salt, user.created_at)
    } catch (error) {
      // 并发注册同一邮箱时，预检查可能都通过，靠唯一约束兜底返回 409 而不是 500
      const message = error instanceof Error ? error.message : String(error)
      if (message.includes('UNIQUE')) {
        return reply.code(409).send({ error: { code: 'EMAIL_TAKEN', message: '邮箱已注册' } })
      }
      throw error
    }

    const authUser: AuthUser = { id: user.id, email: user.email }
    return reply.code(201).send({ token: signToken(authUser), user: authUser })
  })

  app.post('/api/auth/login', async (request, reply) => {
    const parsed = credentials.safeParse(request.body)
    if (!parsed.success) {
      return reply.code(400).send({ error: { code: 'INVALID_INPUT', message: '邮箱或密码格式错误' } })
    }
    const email = parsed.data.email.toLowerCase()
    const row = db.prepare('SELECT * FROM users WHERE email = ?').get(email) as UserRow | undefined
    // 统一报错文案，避免暴露「邮箱是否存在」
    if (!row || !verifyPassword(parsed.data.password, row)) {
      return reply.code(401).send({ error: { code: 'BAD_CREDENTIALS', message: '邮箱或密码错误' } })
    }
    const authUser: AuthUser = { id: row.id, email: row.email }
    return reply.send({ token: signToken(authUser), user: authUser })
  })

  app.get('/api/auth/me', { preHandler: authenticate }, async (request) => {
    return { user: request.user }
  })
}
