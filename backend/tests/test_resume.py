"""断点续跑：事件重建逻辑的单元测试。

覆盖崩溃窗口：
  1. 只有 task_created
  2. 有 assistant_message，没有工具结果
  3. 部分工具已返回
  4. 全部工具返回，等待下一轮模型
  5. 已经 run_finished
"""

from app.agent.loop import rebuild_state


def call(call_id: str, name: str = "calculator", arguments: str = '{"expression":"1+1"}') -> dict:
    return {"id": call_id, "name": name, "arguments": arguments}


def assistant_message(*calls: dict, content: str = "") -> dict:
    return {"type": "assistant_message", "content": content, "tool_calls": list(calls)}


def tool_result(call_id: str, result: str = "2") -> dict:
    return {"type": "tool_result", "id": call_id, "name": "calculator", "result": result}


def test_fresh_run_has_no_pending():
    messages, pending, finished = rebuild_state("hi", [{"type": "task_created"}])
    assert len(messages) == 2  # system + user
    assert pending == []
    assert finished is False


def test_pending_after_assistant_message():
    events = [{"type": "task_created"}, assistant_message(call("c1"))]
    messages, pending, finished = rebuild_state("hi", events)
    assert len(pending) == 1
    assert pending[0]["id"] == "c1"
    assert messages[-1]["role"] == "assistant"
    assert messages[-1]["tool_calls"][0]["function"]["name"] == "calculator"


def test_result_clears_pending():
    events = [
        {"type": "task_created"},
        assistant_message(call("c1")),
        tool_result("c1", "2"),
    ]
    messages, pending, finished = rebuild_state("hi", events)
    assert pending == []
    assert messages[-1] == {"role": "tool", "tool_call_id": "c1", "content": "2"}


def test_partial_results_leave_remaining_pending():
    events = [
        {"type": "task_created"},
        assistant_message(call("c1"), call("c2")),
        tool_result("c1", "2"),
    ]
    _, pending, _ = rebuild_state("hi", events)
    assert [p["id"] for p in pending] == ["c2"]


def test_finished_run_detected():
    events = [
        {"type": "task_created"},
        assistant_message(content="done"),
        {"type": "run_finished", "status": "ok"},
    ]
    _, pending, finished = rebuild_state("hi", events)
    assert finished is True
    assert pending == []


def test_multiple_turns_preserve_order():
    events = [
        {"type": "task_created"},
        assistant_message(call("c1")),
        tool_result("c1", "2"),
        assistant_message(content="答案 2"),
        {"type": "run_finished", "status": "ok"},
    ]
    messages, _, finished = rebuild_state("hi", events)
    roles = [m["role"] for m in messages]
    assert roles == ["system", "user", "assistant", "tool", "assistant"]
    assert finished is True


def test_apply_update_todo():
    import json

    from app.agent.loop import apply_update_todo

    todos, changed = apply_update_todo(
        [], "update_todo", json.dumps({"todos": [{"title": "a", "status": "done"}]})
    )
    assert changed is True
    assert todos[0]["title"] == "a"

    same, changed = apply_update_todo(todos, "run_python", "{}")
    assert changed is False
    assert same is todos


def test_rebuild_user_nudge():
    events = [
        {"type": "task_created"},
        assistant_message(content="开始"),
        {"type": "user_nudge", "text": "还有未完成的待办：A"},
        assistant_message(content="完成"),
    ]
    messages, _, _ = rebuild_state("hi", events)
    assert any(m["role"] == "user" and "还有未完成的待办" in (m.get("content") or "") for m in messages)
