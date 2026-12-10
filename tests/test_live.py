import json
import threading
import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

APPS = ["002", "003", "004"]
IDS = ["app-002", "app-003", "app-004"]
H = {"X-Passcode": "secret"}


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setenv("REPLAY_DELAY_MS", "0")
    monkeypatch.setenv("LIVE_MODEL", "rule")
    monkeypatch.setenv("LIVE_PASSCODE", "secret")
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.delenv("NOTION_DATABASE_ID", raising=False)
    runs = tmp_path / "runs"
    runs.mkdir()
    from app.main import create_app
    return TestClient(create_app(runs_dir=runs)), runs


def start(c, apps=APPS, headers=H):
    return c.post("/api/live", json={"apps": apps}, headers=headers)


def drive(c, sid, decide, order=(*IDS, "batch"), on_first_pending=None):
    """Approve via the API from a helper thread (TestClient buffers whole SSE responses), then read the stream.

    decide(mission_id) -> decision dict. Each POST is retried while the mission is not yet pending (409).
    """
    errors = []

    def approver():
        try:
            for i, mid in enumerate(order):
                deadline = time.monotonic() + 30
                while True:
                    r = c.post(f"/api/approve/{sid}", json={"mission_id": mid, **decide(mid)}, headers=H)
                    if r.status_code == 200:
                        break
                    assert r.status_code == 409, r.text
                    assert time.monotonic() < deadline, f"{mid} never became pending"
                    time.sleep(0.02)
                if i == 0 and on_first_pending:
                    on_first_pending()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=approver, daemon=True)
    t.start()
    events = []
    with c.stream("GET", f"/api/stream/{sid}") as s:
        for line in s.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    t.join(30)
    assert not errors, errors
    return events


def test_live_disabled_without_passcode_env_403(live, monkeypatch):
    c, _ = live
    monkeypatch.delenv("LIVE_PASSCODE")
    r = start(c)
    assert r.status_code == 403
    assert r.json()["detail"] == "live mode disabled"


def test_wrong_passcode_401(live):
    c, _ = live
    assert start(c, headers={"X-Passcode": "nope"}).status_code == 401
    assert start(c, headers={}).status_code == 401


def test_second_live_run_409(live, monkeypatch):
    import app.main as m
    c, _ = live
    gate = threading.Event()
    monkeypatch.setattr(m, "_drive_live", lambda *a, **k: gate.wait(5))
    try:
        assert start(c).status_code == 200
        assert start(c).status_code == 409
    finally:
        gate.set()


def test_daily_cap_blocks(live, monkeypatch):
    c, runs = live
    (runs / "live").mkdir()
    monkeypatch.setenv("LIVE_DAILY_TOKENS", "1000")
    daily = runs / "live" / ".daily.json"
    daily.write_text(json.dumps({"date": date.today().isoformat(), "tokens": 1000, "runs": 0}))
    assert start(c).status_code == 429
    daily.write_text(json.dumps({"date": date.today().isoformat(), "tokens": 0, "runs": 20}))
    assert start(c).status_code == 429
    daily.write_text(json.dumps({"date": "2000-01-01", "tokens": 10**9, "runs": 999}))
    assert start(c).status_code == 200


def test_live_bad_apps_422_or_400(live):
    c, _ = live
    assert start(c, apps=["002"]).status_code == 400
    assert start(c, apps=["002", "999"]).status_code == 400


def test_live_run_full_approval_flow(live):
    c, runs = live
    r = start(c)
    assert r.status_code == 200
    sid, run_id = r.json()["session_id"], r.json()["run_id"]
    events = drive(c, sid, lambda mid: {"decision": "approve"})
    needed = [e for e in events if e["type"] == "approval_needed"]
    assert {e["mission_id"] for e in needed} == set(IDS) | {"batch"}
    first = next(e for e in needed if e["mission_id"] == "app-002")
    assert "recommendation" in first["payload"]["proposal"] and "score" in first["payload"]
    assert events[-1]["type"] == "done"
    assert events[-1]["payload"]["batch_status"] == "done"
    assert (runs / "live" / f"{run_id}.jsonl").stat().st_size > 0
    meta = json.loads((runs / "live" / f"{run_id}.meta.json").read_text())
    assert meta["apps"] == IDS and meta["model"] == "rule"
    d = json.loads((runs / "live" / ".daily.json").read_text())
    assert d["runs"] == 1


def test_approve_wrong_mission_409(live):
    c, _ = live
    sid = start(c).json()["session_id"]
    body = {"mission_id": "batch", "decision": "approve"}
    assert c.post(f"/api/approve/{sid}", json=body, headers=H).status_code == 409  # batch not pending yet
    assert c.post(f"/api/approve/{sid}", json={"mission_id": "app-006", "decision": "approve"},
                  headers=H).status_code == 409
    assert c.post(f"/api/approve/{sid}", json=body, headers={"X-Passcode": "x"}).status_code == 401
    assert c.post("/api/approve/nope", json=body, headers=H).status_code == 404
    drive(c, sid, lambda mid: {"decision": "approve"})
    # already decided -> no longer pending
    assert c.post(f"/api/approve/{sid}", json={"mission_id": "app-002", "decision": "approve"},
                  headers=H).status_code == 409


def test_reject_mission_no_workspace_write(live):
    c, runs = live
    sid = start(c).json()["session_id"]
    events = drive(c, sid, lambda mid: {"decision": "reject" if mid == "app-003" else "approve"})
    assert events[-1]["type"] == "done"
    m = events[-1]["payload"]["missions"]
    assert m["app-003"]["status"] == "rejected"
    assert m["app-002"]["status"] == "done"
    assert not any(e["mission_id"] == "app-003" and e["node"] == "overview" for e in events)
    files = [p.name for p in runs.rglob("*") if p.is_file()]
    assert any("app-002" in n for n in files)
    assert not any("app-003" in n for n in files if not n.endswith(".jsonl"))


def test_approval_timeout_ends_with_generic_error(live, monkeypatch):
    c, _ = live
    monkeypatch.setenv("LIVE_APPROVAL_TIMEOUT_S", "0.2")
    sid = start(c).json()["session_id"]
    events = []
    with c.stream("GET", f"/api/stream/{sid}") as s:
        for line in s.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    assert events[-1]["type"] == "error"
    assert events[-1]["payload"]["message"] == "Live run failed"
    assert start(c).status_code == 200  # slot freed


def test_passcode_failures_rate_limited(live, monkeypatch):
    c, _ = live
    import app.main as m
    now = [1000.0]
    monkeypatch.setattr(m, "_clock", lambda: now[0])
    bad = {"X-Passcode": "nope"}
    for _ in range(5):
        assert start(c, headers=bad).status_code == 401
    assert start(c, headers=bad).status_code == 429
    assert start(c).status_code == 429  # right passcode is blocked too
    assert c.post("/api/approve/x", json={}, headers=H).status_code == 429  # shared across endpoints
    now[0] += 61
    assert start(c).status_code == 200


def test_passcode_global_failure_cap(live, monkeypatch):
    c, _ = live
    import app.main as m
    monkeypatch.setenv("LIVE_MAX_FAILS", "1000")
    monkeypatch.setenv("LIVE_GLOBAL_MAX_FAILS", "3")
    now = [1000.0]
    monkeypatch.setattr(m, "_clock", lambda: now[0])
    for _ in range(3):
        assert start(c, headers={"X-Passcode": "nope"}).status_code == 401
    assert start(c).status_code == 429
    now[0] += 61
    assert start(c).status_code == 200


def test_approve_invalid_edit_result_400(live):
    c, _ = live
    sid = start(c).json()["session_id"]
    r = c.post(f"/api/approve/{sid}", json={"mission_id": "app-002", "decision": "edit",
                                             "result": {"bogus": 1}}, headers=H)
    assert r.status_code == 400
