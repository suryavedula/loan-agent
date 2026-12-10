import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("REPLAY_DELAY_MS", "0")
    runs = tmp_path / "runs"
    runs.mkdir()
    for p in (ROOT / "runs").glob("demo-rule-1.*"):
        shutil.copy(p, runs / p.name)
    from app.main import create_app
    return TestClient(create_app(runs_dir=runs)), runs


def stream(c, run_id):
    r = c.post(f"/api/replay/{run_id}")
    assert r.status_code == 200
    sid = r.json()["session_id"]
    events = []
    with c.stream("GET", f"/api/stream/{sid}") as s:
        for line in s.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


def test_lists_runs(client):
    c, _ = client
    runs = c.get("/api/runs").json()
    assert [r["run_id"] for r in runs] == ["demo-rule-1"]
    assert runs[0]["apps"] == ["app-002", "app-003", "app-004"]


def test_unknown_run_404(client):
    c, _ = client
    assert c.post("/api/replay/nope").status_code == 404
    assert c.get("/api/stream/nope").status_code == 404


def test_replay_stream_emits_done(client):
    c, _ = client
    ev = stream(c, "demo-rule-1")
    assert ev[-1]["type"] == "done"
    assert ev[-1]["payload"]["batch_status"] == "done"
    assert any(e["type"] == "approval_needed" for e in ev)


def test_replay_runs_real_graph(client):
    c, runs = client
    ev = stream(c, "demo-rule-1")
    reviewed = {e["mission_id"] for e in ev if e["type"] == "node" and e["node"] == "review"}
    meta = json.loads((runs / "demo-rule-1.meta.json").read_text())
    assert reviewed == set(meta["apps"])
    missions = ev[-1]["payload"]["missions"]
    assert set(missions) == set(meta["apps"])
    assert all(m["status"] == "done" for m in missions.values())
    assert list((runs / "replays").glob("demo-rule-1-*.audit.jsonl"))


def test_replay_mismatch_emits_error(client):
    c, runs = client
    rec = runs / "demo-rule-1.jsonl"
    lines = rec.read_text().splitlines()
    rec.write_text("\n".join(lines[: len(lines) // 3]) + "\n")
    ev = stream(c, "demo-rule-1")
    assert ev[-1]["type"] == "error"
    assert ev[-1]["payload"]["message"]
