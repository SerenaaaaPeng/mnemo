"""FastAPI 入口：任务创建 + SSE 流式执行 + 历史回放。"""

import asyncio
import json
import os
import uuid

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .agent.loop import InjectedCrash, run_agent
from .config import settings
from .events import RunLog
from .ids import is_valid_id
from .rag import pipeline as kb
from .sandbox.executor import artifact_path, save_workspace_bytes


def _check_run_id(run_id: str) -> str:
    """路径参数里的 run_id 先做格式校验，防止 ../ 穿越出 data/。"""
    if not is_valid_id(run_id):
        raise HTTPException(status_code=404, detail="run 不存在")
    return run_id

# 同一个 run 不允许被并发执行（两个标签页同时连 stream 会重复跑工具）
_run_locks: dict[str, asyncio.Lock] = {}

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

app = FastAPI(title="Agent MVP", version="0.1.0")

# 开发阶段允许 Vite 前端跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class TaskIn(BaseModel):
    message: str


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "mode": "mock" if settings.mock_mode else "llm",
        "model": settings.llm_model if not settings.mock_mode else None,
    }


@app.post("/api/tasks")
def create_task(body: TaskIn, request: Request) -> dict:
    """创建任务只落一条日志，真正执行在 stream 接口（浏览器拿 run_id 后连接）。

    用户身份由 BFF 通过 X-User-Id 传入；本服务不直接对外，只信任 BFF。
    """
    run_id = uuid.uuid4().hex[:12]
    user_id = request.headers.get("x-user-id", "")
    if user_id and not is_valid_id(user_id):
        raise HTTPException(status_code=400, detail="非法的用户标识")
    RunLog(run_id).append(
        {
            "type": "task_created",
            "message": body.message,
            "user_id": user_id,
        }
    )
    return {"run_id": run_id}


@app.get("/api/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request) -> StreamingResponse:
    _check_run_id(run_id)
    events = RunLog.read(run_id)
    task = next((e for e in events if e.get("type") == "task_created"), None)
    if task is None:
        raise HTTPException(status_code=404, detail="run 不存在")

    # 已完成：直接回放历史事件，不再调用模型
    if any(e.get("type") == "run_finished" for e in events):
        async def replay():
            for event in events:
                if event.get("type") in ("task_created", "crash_injected"):
                    continue
                yield _sse(event)

        return StreamingResponse(
            replay(), media_type="text/event-stream", headers=SSE_HEADERS
        )

    lock = _run_locks.setdefault(run_id, asyncio.Lock())
    if lock.locked():
        raise HTTPException(status_code=409, detail="该任务正在运行中")

    # 故障注入只在本机调试时开启，生产环境不会读取这个 header
    crash_stage = None
    if os.getenv("ALLOW_FAULT_INJECTION") == "1":
        crash_stage = request.headers.get("x-crash-stage")

    async def generate():
        try:
            async with lock:
                log = RunLog(run_id)
                try:
                    async for event in run_agent(
                        task["message"],
                        run_id,
                        task.get("user_id", ""),
                        resume=len(events) > 1,
                        crash_stage=crash_stage,
                    ):
                        log.append(event)  # 每个事件先落盘再推送，断线也不丢
                        yield _sse(event)
                except InjectedCrash as exc:
                    # 模拟进程崩溃：不写 error，直接断流，保留已落盘的事件
                    log.append({"type": "crash_injected", "stage": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    err = {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
                    log.append(err)
                    yield _sse(err)
        finally:
            # 运行结束（含客户端断开）后回收锁，避免字典无限增长
            if _run_locks.get(run_id) is lock and not lock.locked():
                _run_locks.pop(run_id, None)

    return StreamingResponse(
        generate(), media_type="text/event-stream", headers=SSE_HEADERS
    )


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    _check_run_id(run_id)
    events = RunLog.read(run_id)
    if not events:
        raise HTTPException(status_code=404, detail="run 不存在")
    return {"run_id": run_id, "events": events}


@app.get("/api/runs/{run_id}/files/{filename}")
def get_artifact(run_id: str, filename: str) -> FileResponse:
    """返回沙箱生成的产物（目前是图片）。路径经过 resolve 校验，防止穿越。"""
    _check_run_id(run_id)
    path = artifact_path(run_id, filename)
    if path is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path)


@app.post("/api/runs/{run_id}/files", status_code=201)
async def upload_run_file(
    run_id: str, request: Request, file: UploadFile = File(...)
) -> dict:
    """把用户附件挂载到该 run 的工作区，供 Agent 的 read_file / inspect_data 使用。"""
    _check_run_id(run_id)
    if not RunLog.read(run_id):
        raise HTTPException(status_code=404, detail="run 不存在")
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件超过 20 MB")
    try:
        return await run_in_threadpool(
            save_workspace_bytes, run_id, file.filename or "upload.bin", data
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ----------------------------------------------------------------- 知识库
def _require_user(request: Request) -> str:
    user_id = request.headers.get("x-user-id", "")
    if not user_id:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    if not is_valid_id(user_id):
        raise HTTPException(status_code=400, detail="非法的用户标识")
    return user_id


@app.post("/api/kb/documents", status_code=201)
async def upload_document(
    request: Request, file: UploadFile = File(...)
) -> dict:
    user_id = _require_user(request)
    data = await file.read()
    try:
        # 解析 + 切分 + 向量化是 CPU 密集操作，放线程池避免堵住事件循环
        return await run_in_threadpool(
            kb.ingest_document, user_id, file.filename or "untitled", data
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/kb/documents")
def list_documents(request: Request) -> dict:
    user_id = _require_user(request)
    return {"documents": kb.list_documents(user_id), "stats": kb.stats(user_id)}


@app.delete("/api/kb/documents/{doc_id}")
def delete_document(doc_id: str, request: Request) -> dict:
    user_id = _require_user(request)
    if not kb.delete_document(user_id, doc_id):
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"ok": True}


@app.get("/api/kb/search")
def search_documents(
    request: Request,
    q: str,
    top_k: int = 5,
    mode: str = "hybrid",
    alpha: float = 0.5,
) -> dict:
    """检索调试接口，也方便评测（mode=hybrid/vector/bm25，alpha 为向量权重）。"""
    user_id = _require_user(request)
    return {
        "query": q,
        "mode": mode,
        "alpha": alpha,
        "results": kb.search(user_id, q, top_k=top_k, mode=mode, alpha=alpha),
    }
