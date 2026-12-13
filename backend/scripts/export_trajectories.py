"""导出 Agent 轨迹，供 SFT / DPO / 拒绝采样使用。

设计要点：
- 成功轨迹（success）、修复后成功（fixed）、失败轨迹（failed）全部保留
- 每条记录带 outcome / final_status / verified / repair_rounds，后续可直接做
  DPO 配对或拒绝采样过滤，不需要回头重算
- messages 是完整对话（system / user / assistant / tool），可直接用于训练

用法：
    .venv/Scripts/python -m scripts.export_trajectories
    .venv/Scripts/python -m scripts.export_trajectories --only success,fixed
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.agent.loop import latest_todos, rebuild_state

BACKEND = Path(__file__).resolve().parent.parent
RUNS_DIR = BACKEND / "data/runs"
OUT_DEFAULT = BACKEND / "data/trajectories/trajectories.jsonl"


def load_events(path: Path) -> list[dict]:
    events = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events


def repair_rounds(events: list[dict]) -> int:
    rounds = 0
    for event in events:
        if event.get("type") != "tool_result":
            continue
        raw = event.get("result", "")
        if event.get("name") == "run_python":
            try:
                ok = json.loads(raw).get("ok", False)
            except json.JSONDecodeError:
                ok = False
            if not ok:
                rounds += 1
        elif '"error"' in raw[:120]:
            rounds += 1
    return rounds


def classify(events: list[dict]) -> dict:
    finish = next((e for e in reversed(events) if e.get("type") == "run_finished"), None)
    verification = next(
        (e for e in reversed(events) if e.get("type") == "verification"), None
    )
    status = finish.get("status", "crashed") if finish else "crashed"
    verified = verification.get("ok") if verification else None
    repairs = repair_rounds(events)

    success = status in ("ok", "already_finished") and verified is not False
    if not success:
        outcome = "failed"
    elif repairs > 0:
        outcome = "fixed"
    else:
        outcome = "success"

    return {
        "outcome": outcome,
        "final_status": status,
        "verified": verified,
        "repair_rounds": repairs,
        "steps": finish.get("steps", 0) if finish else 0,
    }


def build_record(path: Path) -> dict | None:
    events = load_events(path)
    task = next((e for e in events if e.get("type") == "task_created"), None)
    if task is None:
        return None

    memory_text = next(
        (e.get("text", "") for e in events if e.get("type") == "memory_snapshot"), ""
    )
    messages, _, _ = rebuild_state(task.get("message", ""), events, memory_text)

    # 没有完整 assistant 消息的旧轨迹无法直接用于训练
    if not any(m.get("role") == "assistant" for m in messages):
        return None

    answer = "".join(e.get("text", "") for e in events if e.get("type") == "assistant_token")
    tokens = sum(
        e.get("prompt_tokens", 0) + e.get("completion_tokens", 0)
        for e in events
        if e.get("type") == "usage"
    )
    verification = next(
        (e for e in reversed(events) if e.get("type") == "verification"), None
    )
    meta = classify(events)

    return {
        "run_id": path.stem,
        "query": task.get("message", ""),
        **meta,
        "tokens": tokens,
        "tool_calls": sum(1 for e in events if e.get("type") == "tool_call"),
        "memory_used": bool(memory_text),
        "todos": latest_todos(events),
        "artifacts": verification.get("artifacts", []) if verification else [],
        "answer": answer,
        "messages": messages,
        "dedup_key": task.get("message", "").strip().lower()[:200],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    parser.add_argument("--out", type=Path, default=OUT_DEFAULT)
    parser.add_argument(
        "--only",
        default="success,fixed,failed",
        help="逗号分隔的 outcome 过滤，默认全部保留",
    )
    args = parser.parse_args()

    keep = {item.strip() for item in args.only.split(",") if item.strip()}

    records = []
    for path in sorted(args.runs_dir.glob("*.jsonl")):
        record = build_record(path)
        if record and record["outcome"] in keep:
            records.append(record)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    counts = Counter(record["outcome"] for record in records)
    total_repairs = sum(record["repair_rounds"] for record in records)
    print(f"导出 {len(records)} 条轨迹 → {args.out}")
    print(f"  success={counts['success']}  fixed={counts['fixed']}  failed={counts['failed']}")
    print(f"  平均修复轮数：{total_repairs / len(records):.2f}" if records else "  无数据")


if __name__ == "__main__":
    main()
