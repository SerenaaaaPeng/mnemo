import { useEffect, useRef, useState } from 'react'
import './App.css'

// 浏览器只访问 BFF，不直接碰 Python Agent 服务
const API = 'http://127.0.0.1:8080'
const TOKEN_KEY = 'agent_token'

type User = { id: string; email: string }
type KbDoc = { id: string; name: string; chunks: number; created_at: number }
type RunRow = { run_id: string; title: string; created_at: number }

type RunEvent =
  | { type: 'run_started'; mode?: string; model?: string }
  | { type: 'assistant_token'; text: string }
  | { type: 'tool_call'; id: string; name: string; args: Record<string, unknown> }
  | { type: 'tool_result'; id: string; name: string; result: string }
  | {
      type: 'context_compressed'
      before_chars: number
      after_chars: number
      saved_ratio: number
    }
  | { type: 'tools_executed'; count: number; wall_ms: number; concurrent: boolean }
  | {
      type: 'todo_updated'
      todos: { title: string; status: 'pending' | 'done' }[]
    }
  | {
      type: 'verification'
      todos_total: number
      todos_done: number
      pending: string[]
      artifacts: { path: string; bytes: number }[]
      ok: boolean
    }
  | { type: 'verification_retry'; pending: string[] }
  | { type: 'run_finished'; status: string }
  | { type: 'error'; message: string }

export default function App() {
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY) ?? '')
  const [user, setUser] = useState<User | null>(null)
  const [input, setInput] = useState('计算 (3+5)*2 是多少')
  const [events, setEvents] = useState<RunEvent[]>([])
  const [answer, setAnswer] = useState('')
  const [running, setRunning] = useState(false)
  const [runId, setRunId] = useState('')
  const [mode, setMode] = useState<'mock' | 'llm' | 'unknown'>('unknown')
  const [docs, setDocs] = useState<KbDoc[]>([])
  const [uploading, setUploading] = useState(false)
  const [kbError, setKbError] = useState('')
  const [runs, setRuns] = useState<RunRow[]>([])
  const [attachment, setAttachment] = useState<File | null>(null)
  const answerRef = useRef<HTMLDivElement>(null)

  // 用已有 token 换用户信息，失效则退出登录
  useEffect(() => {
    if (!token) return
    fetch(`${API}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setUser(d.user))
      .catch(() => logout())
  }, [])

  useEffect(() => {
    fetch(`${API}/health`)
      .then((r) => r.json())
      .then((d) => setMode(d.agent === 'ok' ? 'llm' : 'mock'))
      .catch(() => setMode('unknown'))
  }, [])

  useEffect(() => {
    answerRef.current?.scrollTo({ top: 1e9 })
  }, [answer])

  useEffect(() => {
    if (token) {
      void loadDocs()
      void loadRuns()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token])

  function logout() {
    localStorage.removeItem(TOKEN_KEY)
    setToken('')
    setUser(null)
  }

  async function loadDocs() {
    const res = await fetch(`${API}/api/kb/documents`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!res.ok) return
    const data = await res.json()
    setDocs(data.documents ?? [])
  }

  async function loadRuns() {
    const res = await fetch(`${API}/api/runs`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!res.ok) return
    const data = await res.json()
    setRuns(data.runs ?? [])
  }

  async function consumeStream(res: Response) {
    if (!res.body) throw new Error('浏览器不支持流式响应')
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        const line = block.split('\n').find((l) => l.startsWith('data: '))
        if (!line) continue
        const ev = JSON.parse(line.slice(6)) as RunEvent
        if (ev.type === 'assistant_token') {
          setAnswer((prev) => prev + ev.text)
        } else {
          setEvents((prev) => [...prev, ev])
        }
      }
    }
  }

  async function openRun(id: string) {
    if (running) return
    setRunning(true)
    setEvents([])
    setAnswer('')
    setRunId(id)
    const row = runs.find((r) => r.run_id === id)
    if (row) setInput(row.title)
    try {
      const res = await fetch(`${API}/api/runs/${id}/stream`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!res.ok) throw new Error(`加载失败（${res.status}）`)
      await consumeStream(res)
    } catch (err) {
      setEvents((prev) => [...prev, { type: 'error', message: String(err) }])
    } finally {
      setRunning(false)
    }
  }

  function newTask() {
    setEvents([])
    setAnswer('')
    setRunId('')
  }

  async function uploadFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    setUploading(true)
    setKbError('')
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await fetch(`${API}/api/kb/documents`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data?.error?.message ?? '上传失败')
      setInput(`请阅读文档《${data.name}》并总结主要内容`)
      await loadDocs()
    } catch (err) {
      setKbError(String(err instanceof Error ? err.message : err))
    } finally {
      setUploading(false)
      e.target.value = ''
    }
  }

  async function removeDoc(docId: string) {
    const res = await fetch(`${API}/api/kb/documents/${docId}`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${token}` },
    })
    if (res.ok) await loadDocs()
  }

  if (!token) {
    return (
      <AuthPage
        onAuth={(t, u) => {
          localStorage.setItem(TOKEN_KEY, t)
          setToken(t)
          setUser(u)
        }}
      />
    )
  }

  async function submit() {
    if (!input.trim() || running) return
    setRunning(true)
    setEvents([])
    setAnswer('')
    const auth = { Authorization: `Bearer ${token}` }
    try {
      const res = await fetch(`${API}/api/tasks`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...auth },
        body: JSON.stringify({ message: input }),
      })
      if (!res.ok) throw new Error(`创建任务失败（${res.status}）`)
      const { run_id } = await res.json()
      setRunId(run_id)

      // 附件先挂载到该 run 的工作区，再开始执行
      if (attachment) {
        const form = new FormData()
        form.append('file', attachment)
        const uploaded = await fetch(`${API}/api/runs/${run_id}/files`, {
          method: 'POST',
          headers: auth,
          body: form,
        })
        if (!uploaded.ok) throw new Error('附件上传失败')
        setAttachment(null)
      }

      const stream = await fetch(`${API}/api/runs/${run_id}/stream`, { headers: auth })
      await consumeStream(stream)
    } catch (err) {
      setEvents((prev) => [...prev, { type: 'error', message: String(err) }])
    } finally {
      setRunning(false)
      void loadRuns()
    }
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  return (
    <div className="page">
      <header className="header">
        <div>
          <h1>墨记 Mnemo</h1>
          <p className="sub">检索文档 · 执行代码 · 记住你</p>
        </div>
        <div className="header-right">
          <span className={`badge ${mode}`}>
            {mode === 'llm' ? 'Agent 在线' : mode === 'mock' ? 'Agent 离线' : '连接中'}
          </span>
          {user && <span className="user">{user.email}</span>}
          <button className="link-btn" onClick={logout}>
            退出
          </button>
        </div>
      </header>

      <div className="kb-bar">
        <span className="kb-label">知识库</span>
        {docs.length === 0 && <span className="empty">还没有文档</span>}
        {docs.map((d) => (
          <span className="chip" key={d.id}>
            {d.name}
            <em>{d.chunks} 段</em>
            <button onClick={() => removeDoc(d.id)} aria-label={`删除 ${d.name}`}>
              ×
            </button>
          </span>
        ))}
        <label className={`upload ${uploading ? 'busy' : ''}`}>
          {uploading ? '解析中…' : '+ 上传文档'}
          <input
            type="file"
            accept=".pdf,.txt,.md,.markdown"
            onChange={uploadFile}
            disabled={uploading}
            hidden
          />
        </label>
        {kbError && <span className="kb-error">{kbError}</span>}
      </div>

      <div className="layout">
        <aside className="sidebar">
          <div className="sidebar-head">
            <h2>历史会话</h2>
            <button className="new-btn" onClick={newTask}>
              + 新任务
            </button>
          </div>
          {runs.length === 0 && <p className="empty">暂无记录</p>}
          {runs.map((run) => (
            <button
              key={run.run_id}
              className={`run-item ${run.run_id === runId ? 'active' : ''}`}
              onClick={() => openRun(run.run_id)}
              title={run.title}
            >
              <span className="run-title">{run.title || '未命名任务'}</span>
              <span className="run-time">{formatTime(run.created_at)}</span>
            </button>
          ))}
        </aside>

        <main className="main">
          <section className="panel steps">
          <h2>执行步骤</h2>
          {events.length === 0 && !running && (
            <p className="empty">还没有任务。输入一个问题开始。</p>
          )}
          {events.map((ev, i) => (
            <EventRow key={i} ev={ev} runId={runId} token={token} />
          ))}
          {running && <div className="pulse">运行中…</div>}
        </section>

        <section className="panel answer-panel">
          <h2>结果</h2>
          <div className="answer" ref={answerRef}>
            {answer || <span className="empty">等待输出…</span>}
            {running && <span className="caret" />}
          </div>
        </section>
        </main>
      </div>

      <footer className="composer">
        <label className={`attach ${attachment ? 'has-file' : ''}`}>
          {attachment ? `📎 ${attachment.name}` : '📎 附件'}
          <input
            type="file"
            hidden
            onChange={(e) => setAttachment(e.target.files?.[0] ?? null)}
          />
        </label>
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="例如：用 Python 画 y=sin(x) 的图像    （Enter 发送，Shift+Enter 换行）"
          rows={2}
        />
        <button onClick={submit} disabled={running || !input.trim()}>
          {running ? '运行中' : '发送'}
        </button>
      </footer>
    </div>
  )
}

function formatTime(ms: number): string {
  const diff = Date.now() - ms
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  const d = new Date(ms)
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(
    d.getMinutes(),
  ).padStart(2, '0')}`
}

/* ---------------------------------------------------------------- 登录页 */
function AuthPage({ onAuth }: { onAuth: (token: string, user: User) => void }) {
  const [isRegister, setIsRegister] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const res = await fetch(`${API}/api/auth/${isRegister ? 'register' : 'login'}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data?.error?.message ?? '请求失败')
      onAuth(data.token, data.user)
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={submit}>
        <h1>墨记 Mnemo</h1>
        <p className="sub">{isRegister ? '创建一个账号' : '登录后开始使用'}</p>
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="邮箱"
          autoComplete="email"
          required
        />
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="密码（至少 6 位）"
          autoComplete={isRegister ? 'new-password' : 'current-password'}
          required
        />
        {error && <p className="auth-error">{error}</p>}
        <button type="submit" disabled={loading}>
          {loading ? '请稍候…' : isRegister ? '注册' : '登录'}
        </button>
        <p className="switch">
          {isRegister ? '已有账号？' : '还没有账号？'}
          <button type="button" className="link-btn" onClick={() => setIsRegister(!isRegister)}>
            {isRegister ? '去登录' : '去注册'}
          </button>
        </p>
      </form>
    </div>
  )
}

/* ---------------------------------------------------------------- 步骤行 */
type PyResult = {
  ok: boolean
  stdout: string
  stderr: string
  images: string[]
  duration_ms: number
}

function EventRow({ ev, runId, token }: { ev: RunEvent; runId: string; token: string }) {
  switch (ev.type) {
    case 'run_started':
      return (
        <div className="row start">
          <span className="dot" /> 任务开始
          {ev.mode && <em>（{ev.mode === 'mock' ? '模拟模式' : ev.model}）</em>}
        </div>
      )
    case 'tool_call': {
      const argsText = JSON.stringify(ev.args)
      return (
        <div className="row tool">
          <span className="tag">调用工具</span>
          <strong>{ev.name}</strong>
          <code>{argsText.length > 140 ? `${argsText.slice(0, 140)}…` : argsText}</code>
        </div>
      )
    }
    case 'tool_result': {
      let py: PyResult | null = null
      if (ev.name === 'run_python') {
        try {
          py = JSON.parse(ev.result) as PyResult
        } catch {
          py = null
        }
      }

      if (py) {
        return (
          <div className="row result py">
            <span className={`tag ${py.ok ? 'ok' : 'bad'}`}>
              {py.ok ? '执行成功' : '执行失败'}
            </span>
            <code>{py.duration_ms} ms</code>
            {py.stdout && <pre className="out">{py.stdout}</pre>}
            {py.stderr && <pre className="err">{py.stderr}</pre>}
            {py.images.map((name) => (
              <ArtifactImage key={name} runId={runId} name={name} token={token} />
            ))}
          </div>
        )
      }

      return (
        <div className="row result">
          <span className="tag ok">工具返回</span>
          <code>{ev.result}</code>
        </div>
      )
    }
    case 'todo_updated':
      return (
        <div className="row result py">
          <span className="tag">待办</span>
          <code>
            {ev.todos.filter((t) => t.status === 'done').length}/{ev.todos.length}
          </code>
          <div className="todos">
            {ev.todos.map((t, i) => (
              <div key={i} className={`todo ${t.status}`}>
                <span>{t.status === 'done' ? '✓' : '○'}</span>
                {t.title}
              </div>
            ))}
          </div>
        </div>
      )
    case 'verification':
      return (
        <div className={`row ${ev.ok ? 'finish' : 'error'}`}>
          <span className="tag">产物校验</span>
          待办 {ev.todos_done}/{ev.todos_total} · 产物 {ev.artifacts.length} 个
          {ev.pending.length > 0 && ` · 未完成：${ev.pending.join('、')}`}
        </div>
      )
    case 'verification_retry':
      return (
        <div className="row start">
          <span className="dot" /> 还有 {ev.pending.length} 项未完成，继续执行…
        </div>
      )
    case 'context_compressed':
      return (
        <div className="row result">
          <span className="tag">上下文压缩</span>
          节省 {(ev.saved_ratio * 100).toFixed(1)}%（{ev.before_chars} → {ev.after_chars} 字）
        </div>
      )
    case 'tools_executed':
      return (
        <div className="row result">
          <span className="tag">工具执行</span>
          {ev.count} 个 · {ev.wall_ms} ms · {ev.concurrent ? '并发' : '串行'}
        </div>
      )
    case 'run_finished':
      return <div className="row finish">✓ 完成（{ev.status}）</div>
    case 'error':
      return <div className="row error">✗ {ev.message}</div>
    default:
      return null
  }
}

/** 图片接口需要 JWT，<img> 带不了请求头，所以先 fetch 成 blob 再显示。 */
function ArtifactImage({ runId, name, token }: { runId: string; name: string; token: string }) {
  const [url, setUrl] = useState('')
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let objectUrl = ''
    let cancelled = false
    fetch(`${API}/api/runs/${runId}/files/${encodeURIComponent(name)}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status))
        return r.blob()
      })
      .then((blob) => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch(() => !cancelled && setFailed(true))
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [runId, name, token])

  if (failed) return <p className="empty">图片加载失败</p>
  if (!url) return <p className="empty">图表加载中…</p>
  return <img className="artifact" src={url} alt={name} />
}
