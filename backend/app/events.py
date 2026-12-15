"""运行事件与 JSONL 持久化。

设计原则：Agent 每做一件事就追加写一行 JSON，进程被杀也不丢已产生的步骤。
这是后面做「Checkpoint 续跑」的基础。
"""

import json
import time
from pathlib import Path
from typing import Any

from .config import RUNS_DIR
from .ids import validate_id


def run_file(run_id: str) -> Path:
    return RUNS_DIR / f"{validate_id(run_id, 'run_id')}.jsonl"


class RunLog:
    """一个 Run 的追加式日志。"""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.path = run_file(run_id)

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        event = {"ts": time.time(), "run_id": self.run_id, **event}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    @staticmethod
    def read(run_id: str) -> list[dict[str, Any]]:
        path = run_file(run_id)
        if not path.exists():
            return []
        events: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    # 进程在写入中途崩溃可能留下半行；跳过坏行，保留其余事件
                    continue
        return events
