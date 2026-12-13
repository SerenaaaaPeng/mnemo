"""待办状态机：从事件重建、状态归一化。"""

import json

from app.agent.loop import latest_todos
from app.agent.tools import _normalize_todos, update_todo_tool


def test_latest_todos_uses_last_event():
    events = [
        {"type": "task_created"},
        {"type": "todo_updated", "todos": [{"title": "a", "status": "pending"}]},
        {"type": "tool_result", "id": "x", "name": "run_python", "result": "{}"},
        {
            "type": "todo_updated",
            "todos": [{"title": "a", "status": "done"}, {"title": "b", "status": "pending"}],
        },
    ]
    todos = latest_todos(events)
    assert [t["status"] for t in todos] == ["done", "pending"]


def test_latest_todos_empty_without_event():
    assert latest_todos([{"type": "task_created"}]) == []


def test_normalize_rejects_bad_items():
    raw = [
        {"title": "ok", "status": "done"},
        {"title": "  ", "status": "done"},
        {"status": "done"},
        "garbage",
        {"title": "bad status", "status": "weird"},
    ]
    todos = _normalize_todos(raw)
    assert len(todos) == 2
    assert todos[1]["status"] == "pending"


def test_update_todo_tool_counts_done():
    payload = json.loads(
        update_todo_tool(
            [{"title": "清洗数据", "status": "done"}, {"title": "建模", "status": "pending"}]
        )
    )
    assert payload["done"] == 1
    assert payload["total"] == 2
