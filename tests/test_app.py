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


def test_replay_cap_returns_429(client, monkeypatch):
    import threading
    import app.main as m
    c, _ = client
    monkeypatch.setenv("MAX_REPLAY_SESSIONS", "1")
    gate = threading.Event()
    monkeypatch.setattr(m, "run_replay", lambda *a, **k: (gate.wait(5), {"missions": {}})[1])
    try:
        assert c.post("/api/replay/demo-rule-1").status_code == 200
        assert c.post("/api/replay/demo-rule-1").status_code == 429
    finally:
        gate.set()


def test_old_sessions_evicted_and_files_deleted(client, monkeypatch):
    c, runs = client
    monkeypatch.setenv("SESSION_TTL_S", "0")
    r = c.post("/api/replay/demo-rule-1")
    sid = r.json()["session_id"]
    with c.stream("GET", f"/api/stream/{sid}") as s:
        for _ in s.iter_lines():
            pass
    old = [p for p in (runs / "replays").iterdir() if sid in p.name]
    assert len(old) == 2  # audit file + workspace dir
    assert c.post("/api/replay/demo-rule-1").status_code == 200
    assert not any(p.exists() for p in old)
    assert c.get(f"/api/stream/{sid}").status_code == 404


@pytest.mark.parametrize("bad", ["..", "demo rule", "demo-rule-1%00", "a%2Fb", "missing"])
def test_run_id_allowlist(client, bad):
    c, _ = client
    assert c.post(f"/api/replay/{bad}").status_code == 404


def test_error_message_is_generic(client):
    c, runs = client
    rec = runs / "demo-rule-1.jsonl"
    lines = rec.read_text().splitlines()
    rec.write_text("\n".join(lines[: len(lines) // 3]) + "\n")
    ev = stream(c, "demo-rule-1")[-1]
    assert ev["payload"]["message"] == "Replay failed: recording does not match the graph"
    assert ev["payload"]["error_type"] == "ReplayMismatch"


def test_index_discloses_rule_based_model(client):
    c, _ = client
    assert "rule-based" in c.get("/").text


def test_corrupt_meta_skipped(client):
    c, runs = client
    (runs / "broken.meta.json").write_text("{not json", encoding="utf-8")
    r = c.get("/api/runs")
    assert r.status_code == 200
    assert [x["run_id"] for x in r.json()] == ["demo-rule-1"]


def test_applications_list(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    c = TestClient(create_app(runs_dir=tmp_path))
    r = c.get("/api/applications")
    assert r.status_code == 200
    apps = r.json()
    assert [a["id"] for a in apps] == [f"app-00{i}" for i in range(1, 7)]
    a2 = next(a for a in apps if a["id"] == "app-002")
    assert a2["applicant"] and a2["amount_chf"] == 30000 and a2["term_months"] == 60
    assert a2["dti"] == round(500 / 9500, 3)
    assert set(a2["documents"]) == {"payslip", "employment_letter", "bank_statement"}
    a3 = next(a for a in apps if a["id"] == "app-003")
    assert a3["missing"] == ["bank_statement"]
    assert all(a["fictional"] for a in apps)


def test_application_documents(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    c = TestClient(create_app(runs_dir=tmp_path))
    r = c.get("/api/applications/app-002")
    assert r.status_code == 200 and "payslip" in r.json()["documents"]
    assert c.get("/api/applications/app-999").status_code == 404
    assert c.get("/api/applications/..%2Fx").status_code == 404
