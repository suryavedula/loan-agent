import json

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from lab.domain import Application
from lab.graph.mission import Deps, build_mission_graph
from lab.harness.audit import AuditLog
from lab.harness.limits import Budget
from lab.harness.model import FakeChatModel
from lab.harness.recorder import Recorder
from lab.skills import Skill
from lab.workspace.local import LocalAdapter

APP = Application(id="app-001", applicant="Fictional Person", amount_chf=20000, term_months=36,
                  monthly_income_chf=6000, monthly_debt_chf=500,
                  documents={"payslip": "Net 6000 CHF", "bank_statement": "Balance 3000 CHF"})
SKILLS = {"dti": Skill("dti", "debt to income", "Compute DTI."),
          "docs": Skill("docs", "document check", "Check documents.")}
PLAN = {"skills": ["dti", "unknown"], "steps": ["check dti"]}
GOOD = {"application_id": "app-001", "recommendation": "proceed", "rationale": "Income is stable.",
        "flags": [{"code": "LOW_BAL", "message": "Low balance", "cites": ["bank_statement"]}]}
BAD = {**GOOD, "flags": [{"code": "X", "message": "m", "cites": ["nope"]}]}


def make(tmp_path, responses, recorder=None, model=None):
    deps = Deps(model=model or FakeChatModel(responses), judge=None, skills=SKILLS,
                workspace=LocalAdapter(tmp_path / "ws"), audit=AuditLog(tmp_path / "audit.jsonl"),
                recorder=recorder or Recorder("off", tmp_path / "r.jsonl"),
                budget=Budget(10_000, 100), run_id="run-1")
    return deps, build_mission_graph(deps, checkpointer=MemorySaver())


CFG = {"configurable": {"thread_id": "t1"}}


def start(graph):
    return graph.invoke({"application": APP.model_dump()}, CFG)


def nodes(deps):
    return {r["node"] for r in deps.audit.read("run-1")}


def ws_files(tmp_path):
    return list((tmp_path / "ws").rglob("*")) if (tmp_path / "ws").exists() else []


def test_pass_first_time_writes_workspace(tmp_path):
    deps, g = make(tmp_path, [PLAN, GOOD])
    out = start(g)
    assert "__interrupt__" in out
    assert out["__interrupt__"][0].value["mission_id"] == "app-001"
    assert ws_files(tmp_path) == []
    out = g.invoke(Command(resume={"decision": "approve"}), CFG)
    assert out["status"] == "done"
    assert out["plan"]["skills"] == ["dti"]
    assert out["workspace_url"]
    assert json.loads((tmp_path / "ws/applications/app-001.json").read_text())["status"] == "done"
    assert nodes(deps) >= {"plan", "implement", "review", "approve", "overview"}


def test_review_retry_then_pass(tmp_path):
    deps, g = make(tmp_path, [PLAN, BAD, GOOD])
    start(g)
    out = g.invoke(Command(resume={"decision": "approve"}), CFG)
    assert out["status"] == "done" and out["attempts"] == 2
    assert nodes(deps) >= {"plan", "implement", "review", "approve", "overview"}


def test_retries_exhausted_needs_human(tmp_path):
    deps, g = make(tmp_path, [PLAN, BAD, BAD, BAD])
    out = start(g)
    assert out["status"] == "needs_human" and out["attempts"] == 3
    assert "__interrupt__" not in out
    assert ws_files(tmp_path) == []
    assert nodes(deps) >= {"plan", "implement", "review"}


def test_reject_no_write(tmp_path):
    deps, g = make(tmp_path, [PLAN, GOOD])
    start(g)
    out = g.invoke(Command(resume={"decision": "reject"}), CFG)
    assert out["status"] == "rejected"
    assert ws_files(tmp_path) == []
    assert nodes(deps) >= {"plan", "implement", "review", "approve"}


def test_edit_reruns_deterministic_checks(tmp_path):
    deps, g = make(tmp_path, [PLAN, GOOD])
    start(g)
    out = g.invoke(Command(resume={"decision": "edit", "result": BAD}), CFG)
    assert out["status"] == "needs_human"
    assert ws_files(tmp_path) == []
    assert nodes(deps) >= {"plan", "implement", "review", "approve"}

    deps2, g2 = make(tmp_path / "b", [PLAN, GOOD])
    start(g2)
    edited = {**GOOD, "recommendation": "request_info"}
    out = g2.invoke(Command(resume={"decision": "edit", "result": edited}), CFG)
    assert out["status"] == "done" and out["result"]["recommendation"] == "request_info"


def test_malformed_output_goes_needs_human(tmp_path):
    deps, g = make(tmp_path, [PLAN, "not json", "{broken"])
    out = start(g)
    assert out["status"] == "needs_human"
    assert ws_files(tmp_path) == []
    assert nodes(deps) >= {"plan", "implement"}
    assert any(r["event"] == "repair" for r in deps.audit.read("run-1"))


def test_budget_exceeded(tmp_path):
    class Costly(FakeChatModel):
        def invoke_json(self, s, u, schema):
            r = super().invoke_json(s, u, schema)
            self.last_usage = {"input_tokens": 20_000, "output_tokens": 1}
            return r
    deps, g = make(tmp_path, None, model=Costly([PLAN, GOOD]))
    out = start(g)
    assert out["status"] == "budget_exceeded"
    assert any(r["event"] == "budget_exceeded" for r in deps.audit.read("run-1"))


def test_replay_uses_recorded_approval(tmp_path):
    path = tmp_path / "rec.jsonl"
    _, g = make(tmp_path / "a", [PLAN, GOOD], recorder=Recorder("record", path))
    start(g)
    first = g.invoke(Command(resume={"decision": "approve"}), CFG)
    _, g2 = make(tmp_path / "b", [PLAN, GOOD], recorder=Recorder("replay", path))
    out = start(g2)
    assert "__interrupt__" not in out
    assert out["status"] == first["status"] == "done"


def test_edit_invalid_result_needs_human(tmp_path):
    deps, g = make(tmp_path, [PLAN, GOOD])
    start(g)
    out = g.invoke(Command(resume={"decision": "edit", "result": {"recommendation": "approve"}}), CFG)
    assert out["status"] == "needs_human" and out["error"]
    assert ws_files(tmp_path) == []
    assert any(r["node"] == "approve" and r["event"] == "error" for r in deps.audit.read("run-1"))


def test_non_dict_decision_needs_human(tmp_path):
    for i, bad in enumerate(["approve", {"no_key": 1}]):
        deps, g = make(tmp_path / str(i), [PLAN, GOOD])
        start(g)
        out = g.invoke(Command(resume=bad), CFG)
        assert out["status"] == "needs_human" and out["error"]
        assert ws_files(tmp_path / str(i)) == []
        assert any(r["node"] == "approve" and r["event"] == "error" for r in deps.audit.read("run-1"))


def test_output_parser_exception_repaired(tmp_path):
    from langchain_core.exceptions import OutputParserException

    class Flaky(FakeChatModel):
        raised = False

        def invoke_json(self, s, u, schema):
            if schema.__name__ == "TriageResult" and not self.raised:
                self.raised = True
                raise OutputParserException("bad json")
            return super().invoke_json(s, u, schema)

    deps, g = make(tmp_path, None, model=Flaky([PLAN, GOOD]))
    out = start(g)
    assert "__interrupt__" in out
    assert any(r["event"] == "repair" for r in deps.audit.read("run-1"))
