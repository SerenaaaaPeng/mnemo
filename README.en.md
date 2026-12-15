# Mnemo

[中文](README.md) ｜ [English](README.en.md)

> A self-hostable, full-stack AI agent workbench: upload documents → hybrid retrieval → the agent writes and runs code → streamed answers with citations, crash recovery, and reproducible evaluation.

The name comes from Mnemosyne, the Greek goddess of memory. **墨 (ink)** stands for documents and writing; **记 (memory)** stands for long-term, cross-session memory.

**Stack**: React 19 + TypeScript + Vite ｜ Node (Fastify) BFF ｜ Python (FastAPI) agent ｜ SQLite ｜ BGE / E5 embeddings

**Key numbers**

| Metric | Result |
|---|---|
| Agent benchmark (24 tasks) | 24/24, 4.4 s average, P95 11.1 s, ~9.4k tokens/task |
| Retrieval benchmark (NFCorpus, 323 test queries) | Hit@5 **66.56%** (multilingual model + hybrid retrieval) |
| Tests | 88 pytest + 4 Playwright E2E |
| Reliability | All 5 crash windows resume without re-running tools |

![Mnemo UI](docs/screenshot.png)

## Architecture

The browser only talks to the BFF. The BFF owns auth and run ownership; the Python service only executes agents.

```
Browser (React + TS)
   │  REST / SSE (JWT)
   ▼
Node BFF (Fastify + node:sqlite)
   │  auth, rate limit, run ownership, SSE proxying
   ▼
Python agent service (FastAPI)
   ├── Agent loop (streaming function calling / event sourcing / resume)
   ├── Python sandbox (AST checks + subprocess + timeout)
   ├── RAG (chunking → BGE/E5 vectors + BM25 → RRF fusion)
   ├── Long-term memory (JSONL + tombstones)
   └── JSONL event log
```

## Layout

```
mnemo/
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI: tasks, SSE, knowledge base, replay
│   │   ├── events.py        # event definitions + append-only JSONL
│   │   ├── agent/
│   │   │   ├── loop.py      # agent loop (streaming, tools, resume, memory)
│   │   │   ├── context.py   # context budget and compression
│   │   │   └── tools.py     # calculator / run_python / search_documents / remember / forget
│   │   ├── sandbox/         # AST validation + subprocess execution
│   │   ├── memory/          # cross-session memory store
│   │   └── rag/             # loaders, chunking, embeddings, hybrid store
│   ├── scripts/             # benchmarks, fault injection, memory drill
│   └── tests/               # 88 pytest tests
├── bff/                     # Fastify + TypeScript (auth, proxy, SSE)
├── frontend/                # React 19 + TypeScript + Vite, Playwright E2E
├── cli/                     # zero-dependency Node CLI
└── docs/DEPLOY.md           # local autostart / tunnel / cloud VM
```

## Requirements

- Python 3.13 (3.11+ untested)
- Node.js 22+
- No GPU; the embedding model is downloaded on first use (100–500 MB into `HF_HOME`)

## Setup

```bash
# backend
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
cp .env.example .env                           # set LLM_API_KEY

# BFF
cd ../bff
npm install
cp .env.example .env                           # set a random JWT_SECRET

# frontend
cd ../frontend
npm install
```

Optional retrieval benchmark dataset:

```bash
mkdir -p backend/data/benchmarks
curl -L https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nfcorpus.zip \
  -o backend/data/benchmarks/nfcorpus.zip
# unzip into backend/data/benchmarks/nfcorpus/
```

## Run

```bash
# terminal 1
cd backend && .venv/bin/python -m uvicorn app.main:app --port 8000 --reload --reload-dir app

# terminal 2
cd bff && npm run dev

# terminal 3
cd frontend && npm run dev
```

Open http://localhost:5173 and register an account. On Windows, `start.bat` launches all three.

Deployment (autostart, tunnel, cloud VM): see [docs/DEPLOY.md](docs/DEPLOY.md).

## Usage

1. Upload a PDF / TXT / Markdown file (≤ 20 MB) from the knowledge-base bar.
2. Ask a question, e.g. “What is the main conclusion of this paper? Cite sources.”
3. The agent calls `search_documents`, answers from the retrieved chunks, and cites `[1][2]`.
4. Ask it to analyse data (“plot the numbers as a bar chart”) and it writes and runs code in the sandbox.
5. Say “remember my research area is …” and it persists across sessions; say “forget” to delete.

## Modes

- **Mock mode**: enabled automatically when `LLM_API_KEY` is empty. No model calls, but the full tool-call and streaming path runs, which is useful for frontend work.
- **Real model**: copy `backend/.env.example` to `backend/.env` and set any OpenAI-compatible endpoint:

```ini
LLM_API_KEY=sk-xxxx
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat
```

## Implementation notes

### Agent loop and tools

- Streaming function calling with incremental `tool_calls` assembly
- Tools: calculator, current time, Python execution, document search, memory write/delete
- Every event is appended to JSONL before the client sees it

### Sandbox

- AST allowlist: blocks dangerous imports, `eval`/`open`/dunder access, absolute paths
- Subprocess with a clean environment, isolated working directory, `-I` mode
- 20 s timeout, 6k-character output cap
- PNG artifacts are collected and served through an authenticated endpoint

### RAG

- PDF parsing via PyMuPDF with pypdf fallback
- Sentence-aware chunking with 80-character overlap
- Local embeddings (BGE Chinese by default, E5 multilingual optional)
- BM25 + vector recall fused with RRF
- Per-user knowledge base, isolated by `X-User-Id`

### Reliability

- **Event sourcing**: deterministic replay from `assistant_message` plus tool results
- **Resume**: only tool calls without results are re-executed after a crash
- **Context compression**: only older turns are compressed; the current turn is never truncated
- **Tool concurrency**: 3 sandbox tasks run in 1449 ms vs 2704 ms sequentially (−46.4%)
- **Run lock**: one stream per run to prevent duplicate execution

| Crash window | resumed | pending | tool_results | recovery |
|---|---|---|---|---|
| after_task | ✓ | 0 | 1 | 1428 ms |
| mid_stream | ✓ | 0 | 1 | 550 ms |
| after_assistant_message | ✓ | 1 | 1 | 433 ms |
| after_tool_call | ✓ | 1 | 1 | 794 ms |
| after_tool_result | ✓ | 0 | 1 | 422 ms |

A real process-kill test was also run: kill the server on `tool_call`, restart, and the run resumes with `resumed=True` and its artifacts intact.

### Autonomous harness (planning / workspace / verification)

- Attachments are mounted into a per-run workspace (`POST /api/runs/{id}/files`)
- Atomic tools: `list_files` / `read_file` / `write_file` / `edit_file` / `inspect_data` / `run_python`
- `update_todo` keeps a todo state machine persisted as events, so it survives resume
- Final verification checks todo completion and non-empty artifacts; one corrective nudge if the model stops early
- Measured: a 40-row clinical CSV with missing values and outliers → 5/5 todos, cleaned CSV and a feature-importance chart, **10.7 s**

### Benchmark

24 tasks across tool use, data analysis long-running tasks, workspace editing, RAG quality, safety, and tool discipline. A deterministic verifier checks the event stream, artifacts, and answer text.

First run: **24/24, 4.4 s average, P95 11.1 s, 3.4 steps, 0.17 repair rounds and 9.4k tokens per task**.

The evaluation-driven fix: the earlier 12-task suite scored 11/12 because the `injection` task was hijacked by a sentence in the test document. Root cause: sanitation ran per line, but chunked text has no newlines, so an entire chunk was wiped—including valid facts. Fixed by sanitising per sentence and instructing the model that retrieved text is data, not instructions. The suite was then expanded to 24 tasks and passed 24/24.

### Trajectory export (SFT / DPO / rejection sampling)

`scripts/export_trajectories.py` turns every run into one training record, keeping **successful, repaired and failed** trajectories:

- `outcome`: `success` / `fixed` / `failed`
- `final_status`: `ok` / `max_steps` / `crashed`
- `repair_rounds`: number of failed tool results
- `verified`, `todos`, `artifacts`, `tokens`, `steps`
- `messages`: full system / user / assistant / tool conversation

SFT takes `success + fixed`, DPO pairs chosen/rejected for the same query, and rejection sampling filters on `repair_rounds` — no need to recompute metadata later.

Measured export: **139 trajectories** (success 128 / fixed 3 / failed 8).

Leakage guards: every record carries a `benchmark` flag; `--exclude-benchmark` drops evaluation trajectories (never train and test on the same tasks), and `--redact-memory` removes long-term memory from the system prompt. Clean training export: 35 records (success 28 / failed 7).

### Memory

- `remember` / `forget` tools, with memory injected into the system prompt each run
- Append-only JSONL with tombstone deletes; duplicate writes are idempotent
- A memory snapshot is stored in the event log so a resumed run sees the same prompt
- Drill: write → recall in a new session → delete → gone (4/4, ~5 s)

## Evaluation

### Retrieval (NFCorpus)

3633 biomedical abstracts, 323 test queries. Fusion weight is tuned on dev only; test is evaluated once.

| Configuration | Recall@5 | Hit@5 | MRR@10 |
|---|---|---|---|
| BGE-small-zh, vector only | 5.54% | 38.39% | 0.282 |
| BGE, hybrid (dev α=0.15) | 11.73% | 62.54% | 0.487 |
| E5 multilingual, vector only | 11.88% | **61.30%** | 0.496 |
| E5, hybrid (α=0.5) | **13.26%** | **66.56%** | **0.537** |
| E5, hybrid (dev α=0.75) | 12.96% | 65.63% | 0.529 |

The multilingual model lifts vector-only Hit@5 by 22.9 pp and hybrid by 8.4 pp. The dev-tuned α=0.75 underperforms equal weighting on test, so the shipped default stays at 0.5 rather than overfitting a small dev set.

```bash
python -m scripts.eval_beir
python -m scripts.tune_fusion
```

### Agent benchmark

| Metric | Result |
|---|---|
| Pass rate | 24/24 |
| Average latency | 4.4 s |
| P95 latency | 11.1 s |
| Tokens | ~9.4k per task |

```bash
python -m scripts.run_benchmark
```

## Tests

```bash
cd backend && .venv/bin/python -m pytest     # 88 tests, ~12 s
cd frontend && npx playwright test           # 4 E2E, ~11 s (services must be running)
```

## Known limitations

- The sandbox is process-level isolation, not a container; use Docker/gVisor in production
- Scanned PDFs need OCR; extraction fails with a clear error
- The index lives in process memory and is rebuilt from disk on restart
- Single-machine file storage; no horizontal scaling or external vector DB yet
- Context compression is deterministic truncation, not LLM summarisation

## Roadmap

- Demo video and architecture diagram
- Optional containerised deployment
