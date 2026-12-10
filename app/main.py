"""FastAPI web app: list recorded runs, replay one through the real graph, stream progress over SSE."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from lab.cli import run_replay

STATIC = Path(__file__).resolve().parent / "static"


class Session:
    def __init__(self, run_id: str, audit_path: Path):
        self.run_id = run_id
        self.audit_path = audit_path
        self.result: dict | None = None
        self.error: str | None = None
        self.finished = threading.Event()


def _to_events(row: dict) -> list[dict]:
    base = {"mission_id": row.get("mission_id"), "node": row.get("node"), "payload": row.get("payload") or {}}
    if row.get("event") not in ("enter", "result"):
        return [{"type": "audit", **base, "payload": {"event": row.get("event"), **base["payload"]}}]
    ev = {"type": "node", **base, "payload": {"event": row["event"], **base["payload"]}}
    if row["node"] in ("approve", "batch_approve") and row["event"] == "result":
        return [{"type": "approval_needed", **base, "payload": {}}, ev]
    return [ev]


def create_app(runs_dir: Path = Path("runs")) -> FastAPI:
    runs_dir = Path(runs_dir)
    app = FastAPI(title="Loan Agent Lab")
    sessions: dict[str, Session] = {}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/runs")
    def list_runs():
        metas = [json.loads(p.read_text(encoding="utf-8")) for p in runs_dir.glob("*.meta.json")]
        return sorted(metas, key=lambda m: m.get("run_id", ""))

    @app.post("/api/replay/{run_id}")
    def replay(run_id: str):
        if "/" in run_id or ".." in run_id or not all(
                (runs_dir / f"{run_id}{s}").is_file() for s in (".jsonl", ".meta.json")):
            raise HTTPException(404, f"run {run_id} not found")
        sid = uuid.uuid4().hex[:12]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        audit_path = runs_dir / "replays" / f"{run_id}-{stamp}-{sid}.audit.jsonl"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.touch()
        sess = Session(run_id, audit_path)
        sessions[sid] = sess

        def work():
            try:
                ws = audit_path.with_name(audit_path.name.replace(".audit.jsonl", ".workspace"))
                sess.result = run_replay(run_id, runs_dir, ws, audit_path)
            except Exception as e:  # ReplayMismatch, etc.
                sess.error = f"{type(e).__name__}: {e}"
            finally:
                sess.finished.set()

        threading.Thread(target=work, daemon=True).start()
        return {"session_id": sid}

    @app.get("/api/stream/{session_id}")
    async def stream(session_id: str):
        sess = sessions.get(session_id)
        if sess is None:
            raise HTTPException(404, "unknown session")
        delay = int(os.getenv("REPLAY_DELAY_MS", "400")) / 1000

        async def gen():
            pos = 0
            buf = ""
            while True:
                done = sess.finished.is_set()
                with sess.audit_path.open("r", encoding="utf-8") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
                buf += chunk
                *lines, buf = buf.split("\n")
                for line in lines:
                    if not line.strip():
                        continue
                    for ev in _to_events(json.loads(line)):
                        yield {"data": json.dumps(ev)}
                        if delay:
                            await asyncio.sleep(delay)
                if done and not chunk:
                    break
                if not lines:
                    await asyncio.sleep(0.05)
            if sess.error:
                yield {"data": json.dumps({"type": "error", "mission_id": None, "node": None,
                                           "payload": {"message": sess.error}})}
            else:
                yield {"data": json.dumps({"type": "done", "mission_id": None, "node": None,
                                           "payload": sess.result})}

        return EventSourceResponse(gen())

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
