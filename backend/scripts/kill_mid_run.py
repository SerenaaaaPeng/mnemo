"""真实崩溃测试：在 Agent 收到 tool_call 时直接杀掉服务进程。

用法（服务需先启动）：
    python -m scripts.kill_mid_run --pid <uvicorn 监听进程 PID>

脚本会打印 run_id；之后重启服务、再次连接 stream 即可验证恢复。
"""

import argparse
import json
import subprocess
import urllib.request

MESSAGE = "用 Python 画出 y=sin(x) 在 -3 到 3 的曲线，保存为 chart.png"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--user", default="kill-test")
    parser.add_argument("--pid", required=True, type=int)
    args = parser.parse_args()

    body = json.dumps({"message": MESSAGE}).encode("utf-8")
    request = urllib.request.Request(
        f"{args.base}/api/tasks",
        data=body,
        headers={"Content-Type": "application/json", "x-user-id": args.user},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        run_id = json.loads(response.read())["run_id"]
    print(run_id, flush=True)

    stream = urllib.request.Request(
        f"{args.base}/api/runs/{run_id}/stream", headers={"x-user-id": args.user}
    )
    try:
        with urllib.request.urlopen(stream, timeout=120) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                if event["type"] in ("tool_call", "tool_result"):
                    print(f"killing server at event: {event['type']}", flush=True)
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(args.pid)],
                        capture_output=True,
                    )
                    return
    except Exception as exc:  # 进程被杀后连接会异常中断，属于预期
        print(f"stream aborted: {type(exc).__name__}", flush=True)


if __name__ == "__main__":
    main()
