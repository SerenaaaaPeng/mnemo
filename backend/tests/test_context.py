"""上下文压缩：预算内不动、超预算截断旧输出、结构保持完整。"""

from app.agent.context import compress_messages, estimate_chars


def make_messages(n_tools: int, chunk_size: int = 2000) -> list[dict]:
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "question"},
    ]
    for i in range(n_tools):
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{i}",
                        "type": "function",
                        "function": {"name": "search_documents", "arguments": "{}"},
                    }
                ],
            }
        )
        messages.append(
            {"role": "tool", "tool_call_id": f"c{i}", "content": "x" * chunk_size}
        )
    return messages


def test_under_budget_unchanged():
    messages = make_messages(2, 100)
    result, stats = compress_messages(messages, budget=100000)
    assert result is messages
    assert stats is None


def test_over_budget_compresses_old_outputs():
    messages = make_messages(10, 2000)
    result, stats = compress_messages(messages, budget=3000)
    assert stats is not None
    assert stats["after_chars"] < stats["before_chars"]
    assert stats["saved_ratio"] > 0.5
    # 最近的消息必须原样保留
    assert result[-1] == messages[-1]
    assert result[-2] == messages[-2]


def test_tool_calls_structure_preserved():
    messages = make_messages(4, 2000)
    result, _ = compress_messages(messages, budget=3000)
    for message in result:
        if message.get("role") == "tool":
            assert "tool_call_id" in message
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                assert call["function"]["name"] == "search_documents"


def test_estimate_positive():
    assert estimate_chars(make_messages(1, 10)) > 0
