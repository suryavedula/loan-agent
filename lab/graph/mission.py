"""Mission subgraph: plan -> implement -> review -> approve -> overview."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError

from lab.domain import Application, TriageResult
from lab.graph import prompts
from lab.graph.state import MissionPlan, MissionState
from lab.harness.audit import AuditLog
from lab.harness.limits import Budget, BudgetExceeded
from lab.harness.model import ChatModel
from lab.harness.recorder import Recorder, ReplayMismatch
from lab.rubric import deterministic_checks, score
from lab.workspace.base import WorkspaceAdapter

MAX_ATTEMPTS = 3
MALFORMED_ERRORS = (ValidationError, json.JSONDecodeError, OutputParserException)


@dataclass
class Deps:
    model: ChatModel
    judge: ChatModel | None
    skills: dict
    workspace: WorkspaceAdapter
    audit: AuditLog
    recorder: Recorder
    budget: Budget
    run_id: str
    threshold: float = 0.7


def build_mission_graph(deps: Deps, checkpointer=None):
    def app_of(state) -> Application:
        a = state["application"]
        return a if isinstance(a, Application) else Application.model_validate(a)

    def audit(state, node, event, payload=None):
        deps.audit.write(deps.run_id, app_of(state).id, node, event, payload or {})

    def charge(model):
        u = model.last_usage
        deps.budget.charge(tokens=int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0)))

    def call(model, system, user, schema):
        out = model.invoke_json(system, user, schema)
        charge(model)
        return out

    def fail(state, node, exc) -> dict:
        if isinstance(exc, BudgetExceeded):
            audit(state, node, "budget_exceeded", {"error": str(exc)})
            return {"status": "budget_exceeded", "error": str(exc)}
        audit(state, node, "error", {"error": f"{type(exc).__name__}: {exc}"})
        return {"status": "needs_human", "error": f"{type(exc).__name__}: {exc}"}

    def plan(state: MissionState) -> dict:
        app = app_of(state)
        audit(state, "plan", "enter")
        try:
            p = call(deps.model, prompts.PLAN_SYSTEM, prompts.plan_user(app.model_dump_json(), deps.skills), MissionPlan)
        except Exception as e:  # noqa: BLE001
            return fail(state, "plan", e)
        p = MissionPlan(skills=[s for s in p.skills if s in deps.skills], steps=p.steps)
        audit(state, "plan", "result", {"skills": p.skills, "steps": len(p.steps)})
        return {"application": app.model_dump(), "plan": p.model_dump(), "attempts": 0, "status": None}

    def implement(state: MissionState) -> dict:
        app = app_of(state)
        attempts = state.get("attempts", 0) + 1
        audit(state, "implement", "enter", {"attempt": attempts})
        plan_ = MissionPlan.model_validate(state.get("plan") or {})
        feedback = (state.get("report") or {}).get("feedback", [])
        user = prompts.implement_user(app, [deps.skills[s].body for s in plan_.skills], plan_.steps, feedback)
        try:
            try:
                res = call(deps.model, prompts.IMPLEMENT_SYSTEM, user, TriageResult)
            except MALFORMED_ERRORS as ve:
                charge(deps.model)
                audit(state, "implement", "repair", {"error": str(ve)[:300]})
                repair = user + "\n\n" + prompts.REPAIR_NOTE.format(error=str(ve)[:500])
                res = call(deps.model, prompts.IMPLEMENT_SYSTEM, repair, TriageResult)
        except MALFORMED_ERRORS as ve:
            audit(state, "implement", "malformed", {"error": str(ve)[:300]})
            return {"attempts": attempts, "status": "needs_human", "error": f"malformed output: {ve}"}
        except Exception as e:  # noqa: BLE001
            return {"attempts": attempts, **fail(state, "implement", e)}
        audit(state, "implement", "result", {"recommendation": res.recommendation, "flags": len(res.flags)})
        return {"attempts": attempts, "result": res.model_dump()}

    def review(state: MissionState) -> dict:
        app = app_of(state)
        audit(state, "review", "enter", {"attempt": state.get("attempts", 0)})
        try:
            rep = score(app, TriageResult.model_validate(state["result"]), deps.judge, deps.threshold)
            if deps.judge is not None:
                charge(deps.judge)
        except Exception as e:  # noqa: BLE001
            return fail(state, "review", e)
        audit(state, "review", "result", {"score": rep.score, "passed": rep.passed, "checks": rep.checks})
        out: dict[str, Any] = {"report": rep.model_dump()}
        if not rep.passed and state.get("attempts", 0) >= MAX_ATTEMPTS:
            out["status"] = "needs_human"
            audit(state, "review", "retries_exhausted", {"attempts": state.get("attempts", 0)})
        return out

    def approve(state: MissionState) -> dict:
        app = app_of(state)
        audit(state, "approve", "enter")
        result = TriageResult.model_validate(state["result"])
        sc = (state.get("report") or {}).get("score")
        if deps.recorder.mode == "replay":
            def missing():
                raise ReplayMismatch(f"no recorded approval for {app.id}")
            decision = deps.recorder.call("approval", app.id, missing)
        else:
            decision = interrupt({"mission_id": app.id, "proposal": result.model_dump(), "score": sc})
            if deps.recorder.mode == "record":
                deps.recorder.call("approval", app.id, lambda: decision)
        try:
            return _handle_decision(state, app, decision)
        except Exception as e:  # noqa: BLE001
            err = f"invalid approval decision: {type(e).__name__}: {e}"
            audit(state, "approve", "error", {"error": err[:300]})
            return {"approval": decision if isinstance(decision, dict) else {"raw": repr(decision)},
                    "status": "needs_human", "error": err}

    def _handle_decision(state, app, decision) -> dict:
        if not isinstance(decision, dict):
            raise TypeError(f"decision must be a dict, got {type(decision).__name__}")
        kind = decision["decision"]
        audit(state, "approve", "result", {"decision": kind})
        if kind == "approve":
            return {"approval": decision}
        if kind == "reject":
            return {"approval": decision, "status": "rejected"}
        if kind == "edit":
            edited = decision["result"]
            edited = edited if isinstance(edited, TriageResult) else TriageResult(**edited)
            checks = deterministic_checks(app, edited)
            audit(state, "approve", "edit_checks", {"checks": checks})
            out = {"approval": {"decision": "edit", "result": edited.model_dump()}, "result": edited.model_dump()}
            if not all(checks.values()):
                out.update(status="needs_human", error=f"edited result failed checks: {checks}")
            return out
        audit(state, "approve", "error", {"error": f"unknown decision {kind!r}"})
        return {"approval": decision, "status": "needs_human", "error": f"unknown decision {kind!r}"}

    def overview(state: MissionState) -> dict:
        app = app_of(state)
        audit(state, "overview", "enter")
        result = TriageResult.model_validate(state["result"])
        sc = (state.get("report") or {}).get("score")
        deps.workspace.upsert_application_status(app.id, "done", result, sc)
        url = deps.workspace.create_report_page(f"Triage report {app.id}", prompts.report_markdown(app, result, sc))
        audit(state, "overview", "result", {"workspace_url": url})
        return {"workspace_url": url, "status": "done"}

    def stop_or(nxt):
        return lambda s: END if s.get("status") else nxt

    def after_review(s):
        if s.get("status"):
            return END
        if s["report"]["passed"]:
            return "approve"
        return "implement" if s.get("attempts", 0) < MAX_ATTEMPTS else END

    g = StateGraph(MissionState)
    for name, fn in [("plan", plan), ("implement", implement), ("review", review),
                     ("approve", approve), ("overview", overview)]:
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", stop_or("implement"), ["implement", END])
    g.add_conditional_edges("implement", stop_or("review"), ["review", END])
    g.add_conditional_edges("review", after_review, ["approve", "implement", END])
    g.add_conditional_edges("approve", stop_or("overview"), ["overview", END])
    g.add_edge("overview", END)
    return g.compile(checkpointer=checkpointer)
