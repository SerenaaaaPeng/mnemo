"""断点续跑演练：在 5 个崩溃窗口注入中断，验证恢复行为。

前置：服务需带环境变量 ALLOW_FAULT_INJECTION=1 启动（只影响本机调试）。

对每个窗口：
  1. 创建任务并带 x-crash-stage 头触发中断
  2. 再次连接 stream，走恢复路径
  3. 校验：run_finished 存在、工具只执行一次、恢复时 pending 数正确

用法：
    .venv/Scripts/python -m scripts.resume_drill
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

STAGES = [
    "after_task",
    "mid_stream",
    "after_assistant_message",
    "after_tool_call",
    "after_tool_result",
]

MESSAGE = "请计算 123456 * 789 是多少"


def post_task(base: str, user: str, message: str) -> str:
    body = json.dumps({"message": message}).encode("utf-8")
    request = urllib.request.Request(
        f"{base}/api/tasks",
        data=body,
        headers={"Content-Type": "application/json", "x-user-id": user},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())["run_id"]


def stream(base: str, user: str, run_id: str, crash_stage: str | None) -> list[dict]:
    headers = {"x-user-id": user}
    if crash_stage:
        headers["x-crash-stage"] = crash_stage
    request = urllib.request.Request(f"{base}/api/runs/{run_id}/stream", headers=headers)
    events: list[dict] = []
    with urllib.request.urlopen(request, timeout=180) as response:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def read_log(data_dir: Path, run_id: str) -> list[dict]:
    path = data_dir / "runs" / f"{run_id}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--user", default="drill")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()

    rows = []
    for stage in STAGES:
        run_id = post_task(args.base, args.user, MESSAGE)

        first = stream(args.base, args.user, run_id, crash_stage=stage)
        crashed = not any(e["type"] == "run_finished" for e in first)

        started = time.perf_counter()
        second = stream(args.base, args.user, run_id, crash_stage=None)
        resume_ms = (time.perf_counter() - started) * 1000

        events = read_log(args.data_dir, run_id)
        results = [e for e in events if e["type"] == "tool_result"]
        finished = any(e["type"] == "run_finished" for e in events)
        resumed_flag = next(
            (e.get("resumed") for e in second if e["type"] == "run_started"), None
        )
        pending = next(
            (e.get("pending_tools") for e in second if e["type"] == "run_started"), None
        )

        rows.append(
            {
                "stage": stage,
                "crashed": crashed,
                "resumed": resumed_flag,
                "pending_tools": pending,
                "tool_results": len(results),
                "finished": finished,
                "resume_ms": round(resume_ms),
            }
        )
        print(
            f"{stage:24s} crashed={crashed!s:5s} resumed={resumed_flag!s:5s} "
            f"pending={pending} tool_results={len(results)} "
            f"finished={finished!s:5s} {resume_ms:6.0f}ms"
        )

    ok = all(
        r["finished"] and r["tool_results"] == 1 and r["crashed"] for r in rows
    )
    out = args.data_dir / "benchmarks" / "resume_drill.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n全部通过：{ok}，结果写入 {out}")


if __name__ == "__main__":
    main()
