import re

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from lab.domain import Application
from lab.graph.mission import Deps
from lab.graph.supervisor import build_supervisor, resume_map
from lab.harness.audit import AuditLog
from lab.harness.limits import Budget
from lab.harness.model import FakeChatModel
from lab.harness.recorder import Recorder
from lab.skills import Skill
from lab.workspace.local import LocalAdapter

SKILLS = {"dti": Skill("dti", "debt to income", "Compute DTI.")}


def mk_app(i):
    return Application(id=f"app-00{i}", applicant=f"Person {i}", amount_chf=20000, term_months=36,
                       monthly_income_chf=6000, monthly_debt_chf=500,
                       documents={f"payslip_{i}": "Net 6000 CHF", f"bank_{i}": "Balance 3000 CHF"})


APPS = [mk_app(i) for i in (1, 2, 3)]


class RoutingModel(FakeChatModel):
    """Answers per application id found in the prompt (missions run in parallel)."""

    def __init__(self):
        super().__init__([])
        self.calls = []

    def invoke_json(self, system, user, schema):
        app_id = re.search(r"app-\d+", user).group(0)
        n = app_id[-1]
        self.calls.append((schema.__name__, app_id))
        if schema.__name__ == "MissionPlan":
            return schema.model_validate({"skills": ["dti"], "steps": ["check"]})
        return schema.model_validate({
            "application_id": app_id, "recommendation": "proceed", "rationale": "Stable income.",
            "flags": [{"code": "LOW_BAL", "message": "Low balance", "cites": [f"bank_{n}"]}]})


def make(tmp_path):
    model = RoutingModel()
    deps = Deps(model=model, judge=None, skills=SKILLS, workspace=LocalAdapter(tmp_path / "ws"),
                audit=AuditLog(tmp_path / "audit.jsonl"), recorder=Recorder("off", tmp_path / "r.jsonl"),
                budget=Budget(100_000, 100), run_id="run-1")
    return deps, build_supervisor(deps, checkpointer=MemorySaver())


CFG = {"configurable": {"thread_id": "s1"}}


def approve_all_missions(g, out):
    pending = out["__interrupt__"]
    ids = {i.value["mission_id"] for i in pending}
    return g.invoke(Command(resume=resume_map(pending, {m: {"decision": "approve"} for m in ids})), CFG)


def test_three_missions_run_and_isolated(tmp_path):
    deps, g = make(tmp_path)
    out = g.invoke({"applications": APPS}, CFG)
    assert {i.value["mission_id"] for i in out["__interrupt__"]} == {"app-001", "app-002", "app-003"}
    out = approve_all_missions(g, out)
    assert set(out["missions"]) == {"app-001", "app-002", "app-003"}
    for app_id, m in out["missions"].items():
        n = app_id[-1]
        assert m["status"] == "done"
        assert m["result"]["application_id"] == app_id
        for f in m["result"]["flags"]:
            assert all(c.endswith(f"_{n}") for c in f["cites"])
    assert out["__interrupt__"][0].value["mission_id"] == "batch"


def test_batch_overview_requires_approval(tmp_path):
    deps, g = make(tmp_path)
    out = approve_all_missions(g, g.invoke({"applications": APPS[:2]}, CFG))
    assert out["__interrupt__"][0].value["mission_id"] == "batch"
    assert not list((tmp_path / "ws").rglob("*batch-overview*"))
    out = g.invoke(Command(resume={"decision": "approve"}), CFG)
    assert out["batch_status"] == "done" and out["batch_url"]
    pages = list((tmp_path / "ws").rglob("*batch-overview*"))
    assert len(pages) == 1
    text = pages[0].read_text()
    assert "app-001" in text and "app-002" in text
    assert any(r["node"] == "batch_overview" for r in deps.audit.read("run-1"))

    deps2, g2 = make(tmp_path / "b")
    approve_all_missions(g2, g2.invoke({"applications": APPS[:2]}, CFG))
    out = g2.invoke(Command(resume={"decision": "reject"}), CFG)
    assert out["batch_status"] == "rejected" and not out.get("batch_url")
    assert not list((tmp_path / "b" / "ws").rglob("*batch-overview*"))


def test_rejects_four_applications(tmp_path):
    deps, g = make(tmp_path)
    with pytest.raises(ValueError):
        g.invoke({"applications": APPS + [mk_app(4)]}, CFG)
    with pytest.raises(ValueError):
        g.invoke({"applications": APPS[:1]}, {"configurable": {"thread_id": "s2"}})
    assert deps.model.calls == []


def test_resume_map_targets_correct_missions(tmp_path):
    deps, g = make(tmp_path)
    out = g.invoke({"applications": APPS}, CFG)
    pending = out["__interrupt__"]
    rm = resume_map(pending, {"app-001": {"decision": "approve"}, "app-002": {"decision": "reject"},
                              "app-003": {"decision": "approve"}})
    assert set(rm) == {i.id for i in pending}
    out = g.invoke(Command(resume=rm), CFG)
    st = {k: v["status"] for k, v in out["missions"].items()}
    assert st == {"app-001": "done", "app-002": "rejected", "app-003": "done"}
    assert "rejected" in out["__interrupt__"][0].value["proposal"]
    with pytest.raises(KeyError):
        resume_map(pending, {"app-001": {"decision": "approve"}})


def test_record_then_replay_supervisor(tmp_path):
    from lab.harness.recorder import RecordingChatModel

    path = tmp_path / "rec.jsonl"
    rec = Recorder("record", path)
    deps = Deps(model=RecordingChatModel(RoutingModel(), rec), judge=None, skills=SKILLS,
                workspace=LocalAdapter(tmp_path / "ws1"), audit=AuditLog(tmp_path / "a1.jsonl"),
                recorder=rec, budget=Budget(100_000, 100), run_id="run-1")
    g = build_supervisor(deps, checkpointer=MemorySaver())
    out = approve_all_missions(g, g.invoke({"applications": APPS}, CFG))
    first = g.invoke(Command(resume={"decision": "approve"}), CFG)
    assert first["batch_status"] == "done"

    class Boom(FakeChatModel):
        def invoke_json(self, s, u, schema):
            raise AssertionError("live model called during replay")

    rep = Recorder("replay", path)
    deps2 = Deps(model=RecordingChatModel(Boom([]), rep), judge=None, skills=SKILLS,
                 workspace=LocalAdapter(tmp_path / "ws2"), audit=AuditLog(tmp_path / "a2.jsonl"),
                 recorder=rep, budget=Budget(100_000, 100), run_id="run-1")
    g2 = build_supervisor(deps2, checkpointer=MemorySaver())
    out = g2.invoke({"applications": APPS}, CFG)
    assert "__interrupt__" not in out
    assert out["batch_status"] == "done" and out["batch_url"]
    summ = lambda o: {k: (v["status"], v["result"]["recommendation"]) for k, v in o["missions"].items()}
    assert summ(out) == summ(first)


def test_invalid_batch_decision_needs_human(tmp_path):
    deps, g = make(tmp_path)
    approve_all_missions(g, g.invoke({"applications": APPS[:2]}, CFG))
    out = g.invoke(Command(resume="yes"), CFG)
    assert out["batch_status"] == "needs_human" and not out.get("batch_url")
    assert not list((tmp_path / "ws").rglob("*batch-overview*"))
    assert any(r["node"] == "batch_approve" and r["event"] == "error" for r in deps.audit.read("run-1"))
