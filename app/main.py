"""FastAPI web app: list recorded runs, replay one through the real graph, stream progress over SSE."""
from __future__ import annotations

import asyncio
from collections import deque
import hmac
import json
import logging
import os
import re
import shutil
import time
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from lab.domain import TriageResult
from lab.cli import _execute, lab_root, norm_app, run_replay, summarize

log = logging.getLogger("app")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
STATIC = Path(__file__).resolve().parent / "static"


class Session:
    def __init__(self, run_id: str, audit_path: Path, live: bool = False):
        self.run_id = run_id
        self.live = live
        self.events: list[dict] = []  # live-only events (approval_needed), streamed alongside the audit file
        self.pending: dict[str, dict] = {}  # mission_id -> interrupt value awaiting a decision
        self.decisions: dict[str, dict] = {}
        self.cond = threading.Condition()
        self.audit_path = audit_path
        self.result: dict | None = None
        self.error: str | None = None
        self.error_type: str | None = None
        self.finished = threading.Event()
        self.finished_at: float | None = None
        self.workspace = audit_path.with_name(audit_path.name.replace(".audit.jsonl", ".workspace"))

    def delete_files(self) -> None:
        if self.live:  # keep the recording/audit/meta so a good live run can become a demo
            shutil.rmtree(self.workspace, ignore_errors=True)
            return
        self.audit_path.unlink(missing_ok=True)
        shutil.rmtree(self.workspace, ignore_errors=True)


def _to_events(row: dict, live: bool = False) -> list[dict]:
    base = {"mission_id": row.get("mission_id"), "node": row.get("node"), "payload": row.get("payload") or {}}
    if row.get("event") not in ("enter", "result"):
        return [{"type": "audit", **base, "payload": {"event": row.get("event"), **base["payload"]}}]
    ev = {"type": "node", **base, "payload": {"event": row["event"], **base["payload"]}}
    if not live and row["node"] in ("approve", "batch_approve") and row["event"] == "result":
        return [{"type": "approval_needed", **base, "payload": {}}, ev]
    return [ev]


DECISIONS = ("approve", "reject", "edit")
_clock = time.monotonic  # injectable for tests
FAIL_WINDOW_S = 60.0
_daily_lock = threading.Lock()


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


def _read_daily(path: Path) -> dict:
    today = date.today().isoformat()
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        d = {}
    if d.get("date") != today:
        d = {"date": today, "tokens": 0, "runs": 0}
    return d


def _write_daily(path: Path, d: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(path)


def _wait_decisions(sess: "Session", pending) -> dict:
    """Publish pending interrupts on the session and block until each has a decision."""
    timeout = float(os.getenv("LIVE_APPROVAL_TIMEOUT_S") or 900)
    with sess.cond:
        for it in pending:
            v = it.value
            mid = v["mission_id"]
            sess.pending[mid] = v
            sess.events.append({"type": "approval_needed", "mission_id": mid,
                                "node": "batch_approve" if mid == "batch" else "approve",
                                "payload": {"proposal": v.get("proposal"), "score": v.get("score")}})
        ids = [it.value["mission_id"] for it in pending]
        if not sess.cond.wait_for(lambda: all(i in sess.decisions for i in ids), timeout=timeout):
            sess.pending.clear()
            raise TimeoutError("approval timed out")
        return {i: sess.decisions.pop(i) for i in ids}


def _drive_live(sess: "Session", ids: list[str], runs_dir: Path) -> dict:
    """Run a recorded live batch; blocks on human approvals via the session."""

    from lab.demo_model import RuleBasedChatModel
    from lab.domain import load_applications
    from lab.harness.limits import Budget
    from lab.harness.recorder import Recorder, RecordingChatModel
    from lab.workspace.factory import make_workspace
    from lab.workspace.local import LocalAdapter

    live_dir = runs_dir / "live"
    kind = os.getenv("LIVE_MODEL") or ("openai" if os.getenv("OPENAI_API_KEY") else "rule")
    if kind == "openai":
        from lab.harness.model import OpenAIChatModel
        inner = OpenAIChatModel()
    else:
        kind, inner = "rule", RuleBasedChatModel()
    (live_dir / f"{sess.run_id}.meta.json").write_text(json.dumps({
        "run_id": sess.run_id, "apps": ids, "model": kind, "live": True,
        "created": datetime.now(timezone.utc).isoformat()}, indent=2), encoding="utf-8")
    recorder = Recorder("record", live_dir / f"{sess.run_id}.jsonl")
    model = RecordingChatModel(inner, recorder)
    if os.getenv("NOTION_TOKEN") and os.getenv("NOTION_DATABASE_ID"):
        workspace = make_workspace()
    else:
        workspace = LocalAdapter(sess.workspace)
    by_id = {a.id: a for a in load_applications(lab_root() / "data" / "applications")}
    budget = Budget(_env_int("LIVE_MAX_TOKENS", 60000), 200)
    try:
        out = _execute(sess.run_id, ids, by_id, model, recorder, workspace, sess.audit_path,
                       budget=budget, decide_all=lambda pending: _wait_decisions(sess, pending))
    finally:
        with _daily_lock:
            path = live_dir / ".daily.json"
            d = _read_daily(path)
            d["tokens"] += budget.tokens
            _write_daily(path, d)
    return summarize(out)


def create_app(runs_dir: Path = Path("runs")) -> FastAPI:
    runs_dir = Path(runs_dir)
    app = FastAPI(title="Loan Agent Lab")
    sessions: dict[str, Session] = {}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    def evict() -> None:
        ttl = float(os.getenv("SESSION_TTL_S", "600"))
        now = time.monotonic()
        for old_id, old in list(sessions.items()):
            if old.finished.is_set() and old.finished_at is not None and now - old.finished_at >= ttl:
                sessions.pop(old_id, None)
                old.delete_files()

    fail_lock = threading.Lock()
    fails_by_ip: dict[str, deque] = {}
    fails_global: deque = deque()

    def check_passcode(request: Request, given: str | None) -> None:
        expected = os.getenv("LIVE_PASSCODE")
        if not expected:
            raise HTTPException(403, "live mode disabled")
        ip = request.client.host if request.client else "unknown"
        now = _clock()
        with fail_lock:
            for q in (fails_global, *fails_by_ip.values()):
                while q and now - q[0] >= FAIL_WINDOW_S:
                    q.popleft()
            for k in [k for k, q in fails_by_ip.items() if not q]:
                del fails_by_ip[k]
            if (len(fails_global) >= _env_int("LIVE_GLOBAL_MAX_FAILS", 30)
                    or len(fails_by_ip.get(ip, ())) >= _env_int("LIVE_MAX_FAILS", 5)):
                raise HTTPException(429, "too many failed passcode attempts, try again later")
            if not hmac.compare_digest((given or "").encode(), expected.encode()):
                fails_by_ip.setdefault(ip, deque()).append(now)
                fails_global.append(now)
                raise HTTPException(401, "wrong passcode")

    @app.post("/api/live")
    def live(request: Request, body: dict, x_passcode: str | None = Header(default=None)):
        check_passcode(request, x_passcode)
        from lab.domain import load_applications
        apps = body.get("apps") if isinstance(body, dict) else None
        if not isinstance(apps, list) or not all(isinstance(a, str) for a in apps):
            raise HTTPException(400, "apps must be a list of 2-3 application ids")
        ids = [norm_app(a) for a in apps]
        known = {a.id for a in load_applications(lab_root() / "data" / "applications")}
        if not 2 <= len(ids) <= 3 or len(set(ids)) != len(ids) or not set(ids) <= known:
            raise HTTPException(400, "apps must be 2-3 distinct known application ids")
        evict()
        live_dir = runs_dir / "live"
        with _daily_lock:
            if any(x.live and not x.finished.is_set() for x in sessions.values()):
                raise HTTPException(409, "a live run is already active")
            d = _read_daily(live_dir / ".daily.json")
            if d["tokens"] >= _env_int("LIVE_DAILY_TOKENS", 300000) or d["runs"] >= _env_int("LIVE_DAILY_RUNS", 20):
                raise HTTPException(429, "daily live limit reached, try again tomorrow")
            d["runs"] += 1
            _write_daily(live_dir / ".daily.json", d)
            sid = uuid.uuid4().hex[:12]
            run_id = "live-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + sid[:6]
            audit_path = live_dir / f"{run_id}.audit.jsonl"
            audit_path.touch()
            sess = Session(run_id, audit_path, live=True)
            sessions[sid] = sess

        def work():
            try:
                sess.result = _drive_live(sess, ids, runs_dir)
            except Exception as e:  # noqa: BLE001
                log.exception("live run %s (session %s) failed", run_id, sid)
                sess.error_type = type(e).__name__
                sess.error = "Live run failed"
            finally:
                with sess.cond:
                    sess.pending.clear()
                sess.finished_at = time.monotonic()
                sess.finished.set()

        threading.Thread(target=work, daemon=True).start()
        return {"session_id": sid, "run_id": run_id}

    @app.post("/api/approve/{session_id}")
    def approve(request: Request, session_id: str, body: dict, x_passcode: str | None = Header(default=None)):
        check_passcode(request, x_passcode)
        sess = sessions.get(session_id)
        if sess is None or not sess.live:
            raise HTTPException(404, "unknown session")
        mid = body.get("mission_id")
        decision = body.get("decision")
        if decision not in DECISIONS:
            raise HTTPException(400, "decision must be approve, reject or edit")
        d: dict = {"decision": decision}
        if decision == "edit":
            if not isinstance(body.get("result"), dict):
                raise HTTPException(400, "edit needs a result object")
            try:
                d["result"] = TriageResult.model_validate(body["result"]).model_dump(mode="json")
            except ValueError:
                raise HTTPException(400, "edit result is not a valid triage result")
        with sess.cond:
            if not isinstance(mid, str) or mid not in sess.pending:
                raise HTTPException(409, "mission is not awaiting approval")
            sess.pending.pop(mid)
            sess.decisions[mid] = d
            sess.cond.notify_all()
        return {"ok": True}

    REQUIRED_DOCS = ["payslip", "employment_letter", "bank_statement"]

    def _apps():
        from lab.domain import load_applications
        return load_applications(lab_root() / "data" / "applications")

    def _summary(a):
        inc = a.monthly_income_chf or 0
        return {
            "id": a.id, "applicant": a.applicant, "amount_chf": a.amount_chf,
            "term_months": a.term_months, "monthly_income_chf": a.monthly_income_chf,
            "monthly_debt_chf": a.monthly_debt_chf,
            "dti": round(a.monthly_debt_chf / inc, 3) if inc else None,
            "documents": sorted(a.documents),
            "missing": [d for d in REQUIRED_DOCS if d not in a.documents],
            "fictional": True,
        }

    @app.get("/api/applications")
    def list_applications():
        return [_summary(a) for a in _apps()]

    @app.get("/api/applications/{app_id}")
    def get_application(app_id: str):
        for a in _apps():
            if a.id == app_id:
                return {**_summary(a), "documents": dict(sorted(a.documents.items()))}
        raise HTTPException(404, "unknown application")

    @app.get("/api/runs")
    def list_runs():
        metas = []
        for p in runs_dir.glob("*.meta.json"):
            try:
                m = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(m, dict):
                    raise ValueError("meta is not an object")
                metas.append(m)
            except (OSError, ValueError):
                log.warning("skipping unreadable run meta %s", p, exc_info=True)
        return sorted(metas, key=lambda m: m.get("run_id", ""))

    @app.post("/api/replay/{run_id}")
    def replay(run_id: str):
        if (not RUN_ID_RE.fullmatch(run_id) or run_id in (".", "..")
                or run_id not in {m.get("run_id") for m in list_runs()}
                or not (runs_dir / f"{run_id}.jsonl").is_file()):
            raise HTTPException(404, "run not found")
        evict()
        if sum(1 for x in sessions.values()
               if not x.live and not x.finished.is_set()) >= int(os.getenv("MAX_REPLAY_SESSIONS", "4")):
            raise HTTPException(429, "too many concurrent replays, try again shortly")
        sid = uuid.uuid4().hex[:12]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        audit_path = runs_dir / "replays" / f"{run_id}-{stamp}-{sid}.audit.jsonl"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.touch()
        sess = Session(run_id, audit_path)
        sessions[sid] = sess

        def work():
            try:
                sess.result = run_replay(run_id, runs_dir, sess.workspace, audit_path)
            except Exception as e:  # ReplayMismatch, etc.
                log.exception("replay %s (session %s) failed", run_id, sid)
                sess.error_type = type(e).__name__
                sess.error = ("Replay failed: recording does not match the graph"
                              if sess.error_type == "ReplayMismatch" else "Replay failed")
            finally:
                sess.finished_at = time.monotonic()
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
            sent = 0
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
                    for ev in _to_events(json.loads(line), sess.live):
                        yield {"data": json.dumps(ev)}
                        if delay:
                            await asyncio.sleep(delay)
                with sess.cond:
                    extra = sess.events[sent:]
                    sent += len(extra)
                for ev in extra:
                    yield {"data": json.dumps(ev)}
                if done and not chunk:
                    break
                if not lines and not extra:
                    await asyncio.sleep(0.05)
            if sess.error:
                yield {"data": json.dumps({"type": "error", "mission_id": None, "node": None,
                                           "payload": {"message": sess.error, "error_type": sess.error_type}})}
            else:
                yield {"data": json.dumps({"type": "done", "mission_id": None, "node": None,
                                           "payload": sess.result})}

        return EventSourceResponse(gen())

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
