"""跨 Session 长期记忆。

存储：data/memory/<user_id>.jsonl，追加写。
- add 记录内容；同一内容重复写入会被去重（幂等）
- 删除写墓碑（tombstone），加载时过滤，避免历史记录被改写
- 每条记忆有短 id，便于精确遗忘
"""

import json
import re
import threading
import time
import uuid
from pathlib import Path

from ..config import DATA_DIR
from ..ids import validate_id

MEMORY_ROOT = DATA_DIR / "memory"
MEMORY_ROOT.mkdir(parents=True, exist_ok=True)

MAX_CONTEXT_CHARS = 1200


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


class MemoryStore:
    def __init__(self, user_id: str):
        validate_id(user_id, "user_id")
        self.user_id = user_id
        self.path = MEMORY_ROOT / f"{user_id}.jsonl"
        self.lock = threading.RLock()
        self.records: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                event = json.loads(line)
                if event.get("type") == "add":
                    self.records[event["id"]] = event
                elif event.get("type") == "delete":
                    self.records.pop(event.get("id"), None)

    def _append(self, event: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def add(self, content: str, tags: list[str] | None = None) -> dict | None:
        content = content.strip()
        if not content:
            return None
        with self.lock:
            normalized = _normalize(content)
            if any(_normalize(r["content"]) == normalized for r in self.records.values()):
                return None  # 幂等：重复内容不重复写入
            record = {
                "type": "add",
                "id": uuid.uuid4().hex[:8],
                "content": content,
                "tags": tags or [],
                "ts": time.time(),
            }
            self._append(record)
            self.records[record["id"]] = record
            return record

    def forget(self, memory_id: str | None = None, text: str | None = None) -> int:
        with self.lock:
            if memory_id:
                targets = [memory_id] if memory_id in self.records else []
            elif text:
                needle = _normalize(text)
                targets = [
                    rid for rid, r in self.records.items() if needle in _normalize(r["content"])
                ]
            else:
                return 0

            for rid in targets:
                self._append({"type": "delete", "id": rid, "ts": time.time()})
                self.records.pop(rid, None)
            return len(targets)

    def list(self) -> list[dict]:
        return sorted(self.records.values(), key=lambda r: r["ts"])

    def context(self, max_chars: int = MAX_CONTEXT_CHARS) -> str:
        lines = []
        used = 0
        for record in self.list():
            line = f"- [{record['id']}] {record['content']}"
            if used + len(line) > max_chars:
                break
            lines.append(line)
            used += len(line)
        return "\n".join(lines)


_stores: dict[str, MemoryStore] = {}
_stores_lock = threading.Lock()
MAX_CACHED_STORES = 256


def get_store(user_id: str) -> MemoryStore:
    with _stores_lock:
        if user_id not in _stores:
            if len(_stores) >= MAX_CACHED_STORES:
                _stores.pop(next(iter(_stores)))
            _stores[user_id] = MemoryStore(user_id)
        return _stores[user_id]
