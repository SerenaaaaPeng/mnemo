"""上下文预算管理。

策略：确定性压缩（不调用额外模型），保证崩溃恢复后重算结果一致。

关键约束：**只压缩历史轮次**。
当前轮（最后一条 assistant 及其后的工具结果）必须原样保留，
否则模型会拿到截断的检索结果，答非所问。

- system / user 永不压缩
- 最后一条 assistant 之后的消息视为当前轮，永不压缩
- 更早的工具输出截断为「前 300 字 + 原长度」
- 若仍超预算，再压到 100 字
"""

import json

SNIPPET = 300
HARD_SNIPPET = 100


def estimate_chars(messages: list[dict]) -> int:
    total = 0
    for message in messages:
        total += len(message.get("content") or "")
        for call in message.get("tool_calls") or []:
            total += len(json.dumps(call, ensure_ascii=False))
    return total


def _current_turn_start(messages: list[dict]) -> int:
    """最后一条 assistant 的下标；它之后的内容属于当前轮。"""
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "assistant":
            return index
    return len(messages)


def _truncate(messages: list[dict], snippet: int, protect_from: int) -> list[dict]:
    result: list[dict] = []
    for index, message in enumerate(messages):
        role = message.get("role")
        content = message.get("content") or ""

        if index >= protect_from or role in ("system", "user") or len(content) <= snippet:
            result.append(message)
            continue

        if role == "tool":
            result.append(
                {
                    **message,
                    "content": content[:snippet]
                    + f"\n…（上下文压缩：原 {len(content)} 字）",
                }
            )
        elif role == "assistant":
            result.append({**message, "content": content[:snippet] + "…（上下文压缩）"})
        else:
            result.append(message)
    return result


def compress_messages(
    messages: list[dict], budget: int
) -> tuple[list[dict], dict | None]:
    """返回 (压缩后的消息, 统计)。未超预算时统计为 None。"""
    before = estimate_chars(messages)
    if before <= budget:
        return messages, None

    protect_from = _current_turn_start(messages)
    result = _truncate(messages, SNIPPET, protect_from)
    if estimate_chars(result) > budget:
        result = _truncate(result, HARD_SNIPPET, _current_turn_start(result))

    after = estimate_chars(result)
    return result, {
        "before_chars": before,
        "after_chars": after,
        "saved_ratio": round(1 - after / before, 4) if before else 0.0,
    }
