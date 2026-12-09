// BFF 自己的数据库：用户 + Run 归属。
// 用 Node 24+ 内置的 node:sqlite，不需要编译原生模块。
import { mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const dataDir = resolve(here, '../data')
mkdirSync(dataDir, { recursive: true })

export const db = new DatabaseSync(resolve(dataDir, 'bff.db'))

db.exec(`
  PRAGMA journal_mode = WAL;
  PRAGMA foreign_keys = ON;

  CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    created_at    INTEGER NOT NULL
  );

  -- Run 归属关系放在 BFF，Python 服务只负责执行，不知道用户是谁
  CREATE TABLE IF NOT EXISTS runs (
    run_id     TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id),
    title      TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
  );

  CREATE INDEX IF NOT EXISTS idx_runs_user ON runs(user_id, created_at DESC);
`)

export type UserRow = {
  id: string
  email: string
  password_hash: string
  salt: string
  created_at: number
}
