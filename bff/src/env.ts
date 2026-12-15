// 必须在其他业务模块之前导入：ESM 会先执行依赖模块的顶层代码，
// 若 .env 在 server.ts 主体里才加载，auth.ts 读到的 JWT_SECRET 就会是空的。
import { existsSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const envFile = resolve(here, '../.env')
if (existsSync(envFile)) process.loadEnvFile(envFile)
