"""API 集成测试：路由、事件流、知识库、产物访问。

不调用真实模型：用 monkeypatch 替换 run_agent，专注验证服务层行为。
知识库用例会真实走一遍解析 + 向量化（模型已缓存）。
"""

import json

from fastapi.testclient import TestClient

import app.main as main
from app.agent.loop import run_agent as real_run_agent

client = TestClient(main.app)


async def fake_agent(message, run_id="", user_id="", resume=False, crash_stage=None):
    yield {"type": "run_started", "mode": "llm", "resumed": resume}
    yield {"type": "assistant_token", "text": "回答："}
    yield {"type": "assistant_token", "text": message}
    yield {"type": "run_finished", "status": "ok"}


def stream(client_: TestClient, run_id: str) -> list[dict]:
    events = []
    with client_.stream("GET", f"/api/runs/{run_id}/stream") as response:
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_create_and_stream(monkeypatch):
    monkeypatch.setattr(main, "run_agent", fake_agent)
    response = client.post(
        "/api/tasks", json={"message": "你好"}, headers={"x-user-id": "api-user"}
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    events = stream(client, run_id)
    types = [e["type"] for e in events]
    assert "run_started" in types
    assert types[-1] == "run_finished"


def test_replay_finished_run(monkeypatch):
    monkeypatch.setattr(main, "run_agent", fake_agent)
    run_id = client.post(
        "/api/tasks", json={"message": "回放"}, headers={"x-user-id": "api-user"}
    ).json()["run_id"]
    stream(client, run_id)

    replayed = stream(client, run_id)
    assert replayed[-1]["type"] == "run_finished"
    assert all(e["type"] != "task_created" for e in replayed)


def test_kb_requires_user():
    assert client.get("/api/kb/documents").status_code == 401


def test_kb_upload_list_delete():
    user = "api-kb-user"
    files = {"file": ("t.md", "# 标题\n\n测试内容：答案是 42。".encode("utf-8"), "text/markdown")}
    response = client.post("/api/kb/documents", files=files, headers={"x-user-id": user})
    assert response.status_code == 201
    doc = response.json()
    assert doc["chunks"] >= 1

    listing = client.get("/api/kb/documents", headers={"x-user-id": user}).json()
    assert any(d["id"] == doc["id"] for d in listing["documents"])

    deleted = client.delete(f"/api/kb/documents/{doc['id']}", headers={"x-user-id": user})
    assert deleted.status_code == 200


def test_artifact_traversal_blocked():
    response = client.get("/api/runs/abc/files/..%2F..%2F.env")
    assert response.status_code == 404


def test_missing_run_returns_404():
    assert client.get("/api/runs/nonexistent").status_code == 404


def test_real_agent_signature_unchanged():
    # 防止 monkeypatch 掩盖签名变更
    import inspect

    params = inspect.signature(real_run_agent).parameters
    assert {"message", "run_id", "user_id", "resume", "crash_stage"} <= set(params)


def test_runlog_read_skips_corrupted_line():
    import uuid

    from app.events import RunLog

    run_id = f"pytest_badline_{uuid.uuid4().hex[:6]}"
    log = RunLog(run_id)
    log.append({"type": "task_created", "message": "ok"})
    with log.path.open("a", encoding="utf-8") as f:
        f.write('{"type": "assistant_token", "text": "半行\n')
    events = RunLog.read(run_id)
    assert len(events) == 1
    assert events[0]["type"] == "task_created"
    log.path.unlink(missing_ok=True)
