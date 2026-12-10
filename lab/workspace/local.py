"""Local filesystem workspace."""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from lab.domain import TriageResult
from lab.workspace.base import WorkspaceAdapter


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "report"


class LocalAdapter(WorkspaceAdapter):
    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self._lock = threading.Lock()

    def upsert_application_status(self, app_id, status, result: TriageResult | None, score):
        doc = {
            "application_id": app_id,
            "status": status,
            "recommendation": result.recommendation if result else None,
            "flags": [f.model_dump() for f in result.flags] if result else [],
            "score": score,
            "updated": datetime.now(timezone.utc).isoformat(),
        }
        path = self.out_dir / "applications" / f"{slugify(app_id)}.json"
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        return str(path)

    def create_report_page(self, title, markdown):
        path = self.out_dir / "reports" / f"{slugify(title)}.md"
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(markdown, encoding="utf-8")
        return str(path)
