"""ID 格式校验：拒绝 user_id / run_id 路径穿越。"""

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.events import RunLog
from app.ids import is_valid_id, validate_id
from app.memory.store import MemoryStore
from app.rag.store import KBIndex
from app.sandbox.executor import workspace_dir


@pytest.mark.parametrize("value", ["abc", "user-1", "__bench__", "a" * 64])
def test_valid_ids(value):
    assert is_valid_id(value)
    assert validate_id(value) == value


@pytest.mark.parametrize(
    "value",
    ["", "../x", "..\\x", "a/b", "a\\b", "C:evil", "a b", "a" * 65, "../../etc/passwd"],
)
def test_invalid_ids(value):
    assert not is_valid_id(value)
    with pytest.raises(ValueError):
        validate_id(value)


def test_storage_rejects_traversal():
    with pytest.raises(ValueError):
        RunLog.read("../outside")
    with pytest.raises(ValueError):
        workspace_dir("../outside")
    with pytest.raises(ValueError):
        MemoryStore("../outside")
    with pytest.raises(ValueError):
        KBIndex("../outside")


def test_api_rejects_bad_user_header():
    client = TestClient(main.app)
    response = client.get("/api/kb/documents", headers={"x-user-id": "../outside"})
    assert response.status_code == 400


def test_api_rejects_bad_run_id():
    client = TestClient(main.app)
    assert client.get("/api/runs/bad.id").status_code == 404
    assert client.get("/api/runs/bad.id/stream").status_code == 404


def test_api_task_rejects_bad_user():
    client = TestClient(main.app)
    response = client.post(
        "/api/tasks", json={"message": "hi"}, headers={"x-user-id": "../outside"}
    )
    assert response.status_code == 400
