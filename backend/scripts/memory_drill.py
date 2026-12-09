"""跨 Session 记忆演练：记住 -> 回忆 -> 忘记 -> 再回忆。

四个独立任务（模拟四次会话），验证记忆的写入、注入、删除与幂等。

用法：
    .venv/Scripts/python -m scripts.memory_drill
"""

import argparse
import json
import uuid
import urllib.request


def _post(base: str, path: str, body: dict, user: str) -> dict:
    request = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-user-id": user},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def run_once(base: str, user: str, message: str) -> tuple[list[dict], str]:
    run_id = _post(base, "/api/tasks", {"message": message}, user)["run_id"]
    request = urllib.request.Request(
        f"{base}/api/runs/{run_id}/stream", headers={"x-user-id": user}
    )
    events = []
    answer = ""
    with urllib.request.urlopen(request, timeout=180) as response:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            events.append(event)
            if event["type"] == "assistant_token":
                answer += event["text"]
    return events, answer


def tools(events: list[dict]) -> list[str]:
    return [e["name"] for e in events if e["type"] == "tool_call"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    user = f"memory-{uuid.uuid4().hex[:6]}"

    results = []

    events1, answer1 = run_once(
        args.base, user, "请记住：我的研究方向是帕金森病的早期筛查。"
    )
    ok1 = "remember" in tools(events1)
    results.append(("写入记忆", ok1, tools(events1), answer1[:60]))

    events2, answer2 = run_once(args.base, user, "我的研究方向是什么？")
    ok2 = "帕金森" in answer2
    results.append(("跨会话回忆", ok2, tools(events2), answer2[:60]))

    events3, answer3 = run_once(args.base, user, "忘记我的研究方向。")
    ok3 = "forget" in tools(events3)
    results.append(("删除记忆", ok3, tools(events3), answer3[:60]))

    events4, answer4 = run_once(args.base, user, "我的研究方向是什么？")
    ok4 = "帕金森" not in answer4
    results.append(("删除后不再出现", ok4, tools(events4), answer4[:60]))

    for name, ok, called, preview in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name:10s} tools={called}  {preview!r}")

    passed = sum(1 for _, ok, _, _ in results if ok)
    print(f"\n{passed}/{len(results)} 通过")
    raise SystemExit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
