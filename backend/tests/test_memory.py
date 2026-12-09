"""长期记忆：幂等写入、按 id/关键词删除、墓碑持久化、上下文格式。"""

import pytest

import app.memory.store as memory_module
from app.agent.loop import build_system_prompt, rebuild_state
from app.memory.store import MemoryStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_module, "MEMORY_ROOT", tmp_path)
    return MemoryStore("test-user")


def test_add_and_list(store):
    record = store.add("研究方向是帕金森病早期筛查", ["研究方向"])
    assert record is not None
    assert record["id"]
    items = store.list()
    assert len(items) == 1
    assert items[0]["content"].startswith("研究方向")


def test_duplicate_is_idempotent(store):
    store.add("喜欢用 Python")
    assert store.add("  喜欢用 Python  ") is None
    assert len(store.list()) == 1


def test_forget_by_text(store):
    store.add("研究方向是帕金森病")
    store.add("常用工具是 numpy")
    removed = store.forget(text="帕金森")
    assert removed == 1
    assert [r["content"] for r in store.list()] == ["常用工具是 numpy"]


def test_forget_by_id(store):
    record = store.add("临时信息")
    assert store.forget(memory_id=record["id"]) == 1
    assert store.list() == []


def test_persistence_and_tombstone(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_module, "MEMORY_ROOT", tmp_path)
    first = MemoryStore("persist-user")
    record = first.add("会被删除的记忆")
    first.add("保留的记忆")

    second = MemoryStore("persist-user")
    assert len(second.list()) == 2
    second.forget(memory_id=record["id"])

    third = MemoryStore("persist-user")
    assert [r["content"] for r in third.list()] == ["保留的记忆"]


def test_context_format(store):
    record = store.add("研究方向是帕金森病")
    context = store.context()
    assert record["id"] in context
    assert "帕金森" in context


def test_system_prompt_includes_memory():
    prompt = build_system_prompt("- [abc] 研究方向是帕金森病")
    assert "长期记忆" in prompt
    assert "帕金森" in prompt


def test_rebuild_uses_memory_snapshot():
    events = [{"type": "task_created"}]
    messages, _, _ = rebuild_state("问题", events, memory_text="- [abc] 帕金森病")
    assert "帕金森" in messages[0]["content"]
