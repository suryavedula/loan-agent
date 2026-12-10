"""Append-only JSONL audit log."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def write(self, run_id: str, mission_id: str, node: str, event: str, payload: dict) -> None:
        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "run_id": run_id,
            "mission_id": mission_id,
            "node": node,
            "event": event,
            "payload": payload,
        }
        line = json.dumps(row, default=str) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)

    def read(self, run_id: str) -> list[dict]:
        with self._lock:
            if not self.path.exists():
                return []
            text = self.path.read_text(encoding="utf-8")
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        return [r for r in rows if r.get("run_id") == run_id]
