export type AuthUser = {
  id: string
  email: string
}

declare module 'fastify' {
  interface FastifyRequest {
    user?: AuthUser
  }
}
