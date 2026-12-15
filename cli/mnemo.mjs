#!/usr/bin/env node
// 墨记 Mnemo CLI：登录、提问（流式）、上传文档、查看历史。
// 无第三方依赖，只用 Node 内置的 fetch / FormData / fs。

import { readFile, writeFile, mkdir } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, basename, join } from 'node:path'

const DEFAULT_BASE = process.env.MNEMO_API || process.env.AGENT_API || 'http://127.0.0.1:8080'
const CONFIG_PATH =
  process.env.MNEMO_CONFIG || join(homedir(), '.mnemo.json')

const dim = (s) => `\x1b[2m${s}\x1b[0m`
const cyan = (s) => `\x1b[36m${s}\x1b[0m`
const green = (s) => `\x1b[32m${s}\x1b[0m`
const red = (s) => `\x1b[31m${s}\x1b[0m`
const bold = (s) => `\x1b[1m${s}\x1b[0m`

async function loadConfig() {
  try {
    return JSON.parse(await readFile(CONFIG_PATH, 'utf8'))
  } catch {
    return { base: DEFAULT_BASE }
  }
}

async function saveConfig(config) {
  await mkdir(dirname(CONFIG_PATH), { recursive: true })
  await writeFile(CONFIG_PATH, JSON.stringify(config, null, 2), { mode: 0o600 })
}

function authHeaders(config) {
  return config.token ? { Authorization: `Bearer ${config.token}` } : {}
}

async function api(config, path, options = {}) {
  const response = await fetch(`${config.base}${path}`, {
    ...options,
    signal: options.signal ?? AbortSignal.timeout(30_000),
    headers: { ...authHeaders(config), ...(options.headers || {}) },
  })
  const text = await response.text()
  let data
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = { raw: text }
  }
  if (!response.ok) {
    const message = data?.error?.message || data?.detail || `HTTP ${response.status}`
    throw new Error(message)
  }
  return data
}

async function loginOrRegister(config, action, email, password) {
  if (!email || !password) {
    throw new Error(`用法：mnemo ${action} <email> <password>`)
  }
  const data = await api(config, `/api/auth/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  })
  config.token = data.token
  config.email = data.user.email
  await saveConfig(config)
  console.log(green(`✓ 已${action === 'register' ? '注册' : '登录'}：${data.user.email}`))
}

async function ask(config, parts) {
  const message = parts.join(' ').trim()
  if (!message) throw new Error('用法：agent ask <问题>')

  const { run_id } = await api(config, '/api/tasks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
  })

  const response = await fetch(`${config.base}/api/runs/${run_id}/stream`, {
    headers: authHeaders(config),
  })
  if (!response.ok || !response.body) throw new Error('无法连接事件流')

  const decoder = new TextDecoder()
  let buffer = ''
  for await (const chunk of response.body) {
    buffer += decoder.decode(chunk, { stream: true })
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() ?? ''
    for (const block of blocks) {
      const line = block.split('\n').find((l) => l.startsWith('data: '))
      if (!line) continue
      const event = JSON.parse(line.slice(6))
      render(event)
    }
  }
  process.stdout.write('\n' + dim(`run_id: ${run_id}\n`))
}

function render(event) {
  switch (event.type) {
    case 'tool_call':
      process.stdout.write(`\n${cyan('→ 工具')} ${bold(event.name)} ${dim(JSON.stringify(event.args))}\n`)
      break
    case 'tool_result': {
      const preview = String(event.result).replace(/\s+/g, ' ').slice(0, 120)
      process.stdout.write(`${dim(`  ← ${preview}`)}\n`)
      break
    }
    case 'assistant_token':
      process.stdout.write(event.text)
      break
    case 'context_compressed':
      process.stdout.write(`\n${dim(`  [上下文压缩 ${(event.saved_ratio * 100).toFixed(0)}%]`)}\n`)
      break
    case 'tools_executed':
      process.stdout.write(
        dim(`  [${event.count} 个工具 · ${event.wall_ms}ms · ${event.concurrent ? '并发' : '串行'}]\n`),
      )
      break
    case 'error':
      process.stdout.write(`\n${red(`✗ ${event.message}`)}\n`)
      break
    case 'run_finished':
      process.stdout.write(`\n${green('✓ 完成')}\n`)
      break
    default:
      break
  }
}

async function listRuns(config) {
  const data = await api(config, '/api/runs')
  if (!data.runs?.length) {
    console.log(dim('还没有历史任务'))
    return
  }
  for (const run of data.runs) {
    const time = new Date(run.created_at).toLocaleString('zh-CN')
    console.log(`${bold(run.run_id)}  ${dim(time)}  ${run.title}`)
  }
}

async function showRun(config, runId) {
  if (!runId) throw new Error('用法：agent show <run_id>')
  const response = await fetch(`${config.base}/api/runs/${runId}/stream`, {
    headers: authHeaders(config),
  })
  if (!response.ok) throw new Error('run 不存在或无权访问')
  const decoder = new TextDecoder()
  let buffer = ''
  for await (const chunk of response.body) {
    buffer += decoder.decode(chunk, { stream: true })
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() ?? ''
    for (const block of blocks) {
      const line = block.split('\n').find((l) => l.startsWith('data: '))
      if (line) render(JSON.parse(line.slice(6)))
    }
  }
}

async function upload(config, filePath) {
  if (!filePath) throw new Error('用法：agent upload <文件路径>')
  const content = await readFile(filePath)
  const form = new FormData()
  form.append('file', new Blob([content]), basename(filePath))
  const data = await api(config, '/api/kb/documents', {
    method: 'POST',
    body: form,
    signal: AbortSignal.timeout(120_000),
  })
  console.log(green(`✓ 已上传 ${data.name}：${data.chunks} 个片段`))
}

async function listDocs(config) {
  const data = await api(config, '/api/kb/documents')
  if (!data.documents?.length) {
    console.log(dim('知识库为空'))
    return
  }
  for (const doc of data.documents) {
    console.log(`${bold(doc.id)}  ${doc.name}  ${dim(`${doc.chunks} 段`)}`)
  }
}

function help() {
  console.log(`${bold('墨记 Mnemo CLI')}

用法：
  mnemo register <email> <password>   注册并保存 token
  mnemo login <email> <password>      登录并保存 token
  mnemo ask <问题>                    提问，流式输出工具调用与回答
  mnemo runs                          查看历史任务
  mnemo show <run_id>                 回放某次任务
  mnemo upload <文件>                 上传 PDF / MD 到知识库
  mnemo docs                          查看知识库文档

环境变量：
  MNEMO_API    BFF 地址（默认 ${DEFAULT_BASE}）
  配置文件：${CONFIG_PATH}`)
}

async function main() {
  const [command, ...args] = process.argv.slice(2)
  const config = await loadConfig()
  config.base = config.base || DEFAULT_BASE

  try {
    switch (command) {
      case 'register':
      case 'login':
        await loginOrRegister(config, command, args[0], args[1])
        break
      case 'ask':
        if (!config.token) throw new Error('请先登录：mnemo login <email> <password>')
        await ask(config, args)
        break
      case 'runs':
        if (!config.token) throw new Error('请先登录')
        await listRuns(config)
        break
      case 'show':
        if (!config.token) throw new Error('请先登录')
        await showRun(config, args[0])
        break
      case 'upload':
        if (!config.token) throw new Error('请先登录')
        await upload(config, args[0])
        break
      case 'docs':
        if (!config.token) throw new Error('请先登录')
        await listDocs(config)
        break
      default:
        help()
    }
  } catch (error) {
    console.error(red(`✗ ${error.message}`))
    process.exit(1)
  }
}

main()
