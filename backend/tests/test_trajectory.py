"""轨迹导出：成功/修复/失败分类与元数据。"""

import json

from scripts.export_trajectories import build_record, classify


def events(status="ok", verified=True, failed_tool=False, user_id=""):
    task = {"type": "task_created", "message": "测试任务"}
    if user_id:
        task["user_id"] = user_id
    base = [
        task,
        {
            "type": "assistant_message",
            "content": "开始",
            "tool_calls": [{"id": "c1", "name": "run_python", "arguments": "{}"}],
        },
        {"type": "tool_call", "id": "c1", "name": "run_python", "args": {}},
        {
            "type": "tool_result",
            "id": "c1",
            "name": "run_python",
            "result": json.dumps({"ok": not failed_tool, "stdout": "", "stderr": "boom"}),
        },
        {
            "type": "assistant_message",
            "content": "完成",
            "tool_calls": [],
        },
        {"type": "usage", "prompt_tokens": 10, "completion_tokens": 5},
    ]
    if verified is not None:
        base.append({"type": "verification", "ok": verified, "artifacts": []})
    if status:
        base.append({"type": "run_finished", "status": status, "steps": 2})
    return base


def test_classify_success():
    meta = classify(events())
    assert meta["outcome"] == "success"
    assert meta["repair_rounds"] == 0
    assert meta["verified"] is True


def test_classify_fixed():
    meta = classify(events(failed_tool=True))
    assert meta["outcome"] == "fixed"
    assert meta["repair_rounds"] == 1


def test_classify_failed_verification():
    meta = classify(events(verified=False))
    assert meta["outcome"] == "failed"


def test_classify_crashed():
    meta = classify(events(status=None))
    assert meta["outcome"] == "failed"
    assert meta["final_status"] == "crashed"


def test_benchmark_flag(tmp_path):
    path = tmp_path / "bench.jsonl"
    path.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in events(user_id="__bench__")),
        encoding="utf-8",
    )
    record = build_record(path)
    assert record["benchmark"] is True


def test_redact_memory(tmp_path):
    evs = events()
    evs.insert(1, {"type": "memory_snapshot", "text": "- [abc] 研究方向是帕金森病"})
    path = tmp_path / "mem.jsonl"
    path.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in evs), encoding="utf-8"
    )
    record = build_record(path, redact_memory=True)
    system = record["messages"][0]["content"]
    assert "帕金森" not in system


def test_build_record_has_metadata(tmp_path):
    path = tmp_path / "run1.jsonl"
    path.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in events(failed_tool=True)),
        encoding="utf-8",
    )
    record = build_record(path)
    assert record is not None
    assert record["outcome"] == "fixed"
    assert record["repair_rounds"] == 1
    assert record["final_status"] == "ok"
    assert record["tokens"] == 15
    assert any(m["role"] == "assistant" for m in record["messages"])
    assert record["dedup_key"] == "测试任务"
