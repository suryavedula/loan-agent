import json
import re

import pytest

from lab.cli import main
from lab.demo_model import RuleBasedChatModel
from lab.domain import TriageResult, load_applications
from lab.graph.state import MissionPlan
from lab.rubric import JudgeVerdict
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "applications"


def run(tmp_path, *extra, apps="002,003,004", mode="fake"):
    return main(["run", "--apps", apps, "--mode", mode, "--runs-dir", str(tmp_path / "runs"),
                 "--workspace-dir", str(tmp_path / "out"), *extra])


def test_fake_run_end_to_end(tmp_path, capsys):
    rc = run(tmp_path, "--auto-approve", "--run-id", "t1")
    assert rc == 0
    out = capsys.readouterr().out
    assert "t1" in out
    audit = tmp_path / "runs" / "t1.audit.jsonl"
    assert audit.exists()
    rows = [json.loads(line) for line in audit.read_text().splitlines()]
    done = {r["mission_id"] for r in rows if r["node"] == "overview" and r["event"] == "result"}
    assert done == {"app-002", "app-003", "app-004"}
    meta = json.loads((tmp_path / "runs" / "t1.meta.json").read_text())
    assert meta["model"] == "rule" and meta["apps"] == ["app-002", "app-003", "app-004"]
    assert len(re.findall(r"\| app-00\d \| done \|", out)) == 3


def test_rule_model_flags_match_data():
    apps = {a.id: a for a in load_applications(DATA)}
    m = RuleBasedChatModel()
    expect = {"app-001": (set(), "proceed"), "app-002": ({"INCOME_MISMATCH"}, "escalate"),
              "app-003": ({"MISSING_DOC"}, "request_info"), "app-004": ({"DTI_HIGH"}, "escalate")}
    for app_id, (codes, rec) in expect.items():
        r = m.invoke_json("sys", f"APPLICATION: {app_id}", TriageResult)
        assert {f.code for f in r.flags} == codes and r.recommendation == rec, app_id
        assert all(c in apps[app_id].documents for f in r.flags for c in f.cites)
    assert m.invoke_json("s", "app-001", MissionPlan).skills
    assert m.invoke_json("s", "app-001", JudgeVerdict).score == 0.9
    assert m.last_usage == {"input_tokens": 0, "output_tokens": 0}


def test_replay_cli_matches_record(tmp_path, capsys):
    assert run(tmp_path, "--auto-approve", "--run-id", "r1", mode="record", apps="002,003") == 0
    rec_out = capsys.readouterr().out
    assert run(tmp_path, "--run-id", "r1", mode="replay", apps="002,003") == 0
    rep_out = capsys.readouterr().out
    rows = lambda s: re.findall(r"^\| app-\d+ .*$", s, re.M)
    assert rows(rec_out) == rows(rep_out) and len(rows(rec_out)) == 2


def test_replay_requires_run_id(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, mode="replay")


def test_unknown_app_writes_nothing(tmp_path):
    with pytest.raises(SystemExit) as e:
        run(tmp_path, "--run-id", "bad", apps="002,999")
    assert e.value.code not in (0, None)
    assert not (tmp_path / "runs").exists() or not list((tmp_path / "runs").iterdir())


def test_replay_missing_recording_writes_nothing(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, "--run-id", "nope", mode="replay")
    assert not (tmp_path / "runs").exists() or not list((tmp_path / "runs").iterdir())


def test_replay_does_not_touch_recorded_files(tmp_path):
    assert run(tmp_path, "--auto-approve", "--run-id", "r2", mode="record", apps="002,003") == 0
    runs = tmp_path / "runs"
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in runs.iterdir()}
    assert run(tmp_path, "--run-id", "r2", mode="replay", apps="002,003") == 0
    after = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in runs.iterdir() if p.is_file()}
    assert after == before
    assert len(list((runs / "replays").glob("r2-*.audit.jsonl"))) == 1


def test_replay_apps_default_from_meta_and_mismatch(tmp_path, capsys):
    assert run(tmp_path, "--auto-approve", "--run-id", "r3", mode="record", apps="002,003") == 0
    capsys.readouterr()
    argv = ["run", "--mode", "replay", "--run-id", "r3", "--runs-dir", str(tmp_path / "runs"),
            "--workspace-dir", str(tmp_path / "out")]
    assert main(argv) == 0
    assert len(re.findall(r"^\| app-\d+ ", capsys.readouterr().out, re.M)) == 2
    with pytest.raises(SystemExit):
        main([*argv, "--apps", "004,005"])


def test_lab_root_env_override(tmp_path, monkeypatch):
    import shutil
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    shutil.copytree(DATA, root / "data" / "applications")
    shutil.copytree(DATA.parent.parent / "skills", root / "skills")
    # remove one application from the override root: unknown only if LAB_ROOT is honoured
    shutil.rmtree(root / "data" / "applications" / "app-002")
    monkeypatch.setenv("LAB_ROOT", str(root))
    with pytest.raises(SystemExit, match="unknown applications"):
        run(tmp_path, "--auto-approve", "--run-id", "t-root", apps="002")
