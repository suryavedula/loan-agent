"""Supervisor: fan out 2-3 missions in parallel, then a gated batch overview."""
from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from lab.domain import Application
from lab.graph.mission import Deps, build_mission_graph
from lab.harness.recorder import ReplayMismatch

MIN_APPS, MAX_APPS = 2, 3


def merge_reducer(left: dict | None, right: dict | None) -> dict:
    return {**(left or {}), **(right or {})}


class SupervisorState(TypedDict, total=False):
    applications: list
    missions: Annotated[dict[str, dict], merge_reducer]
    batch_approval: dict | None
    batch_status: str | None
    batch_url: str | None


class MissionInput(TypedDict):
    application: dict


def resume_map(pending_interrupts, decisions_by_mission: dict[str, dict]) -> dict:
    """Build a Command(resume=...) payload for several simultaneously paused missions.

    pending_interrupts: `result["__interrupt__"]` or `graph.get_state(cfg).interrupts`.
    Each interrupt's value["mission_id"] selects its decision; raises KeyError if one is missing.
    Usage: graph.invoke(Command(resume=resume_map(pending, {"app-001": {"decision": "approve"}})), cfg)
    """
    return {i.id: decisions_by_mission[i.value["mission_id"]] for i in pending_interrupts}


def _validate(apps) -> list[Application]:
    apps = list(apps or [])
    if not MIN_APPS <= len(apps) <= MAX_APPS:
        raise ValueError(f"supervisor needs {MIN_APPS}-{MAX_APPS} applications, got {len(apps)}")
    out = [a if isinstance(a, Application) else Application.model_validate(a) for a in apps]
    ids = [a.id for a in out]
    if len(set(ids)) != len(ids):
        raise ValueError(f"duplicate application ids: {ids}")
    return out


def summary_markdown(missions: dict[str, dict]) -> str:
    rows = ["| application | status | recommendation | score | workspace_url |", "|---|---|---|---|---|"]
    for app_id in sorted(missions):
        m = missions[app_id]
        status = m.get("status") or "unknown"
        done = status == "done"
        rec = (m.get("result") or {}).get("recommendation", "") if done else ""
        sc = (m.get("report") or {}).get("score") if done else None
        sc = "" if sc is None else f"{sc:.2f}"
        url = (m.get("workspace_url") or "") if done else ""
        rows.append(f"| {app_id} | {status} | {rec} | {sc} | {url} |")
    triaged = sum(1 for m in missions.values() if m.get("status") == "done")
    return f"Triaged: {triaged}/{len(missions)}\n\n" + "\n".join(rows) + "\n"


def build_supervisor(deps: Deps, checkpointer=None):
    mission = build_mission_graph(deps)  # inherits the parent's checkpointer

    def audit(node, event, payload=None):
        deps.audit.write(deps.run_id, "batch", node, event, payload or {})

    def start(state: SupervisorState) -> dict:
        apps = _validate(state.get("applications"))
        audit("start", "enter", {"applications": [a.id for a in apps]})
        return {"applications": [a.model_dump() for a in apps]}

    def fan_out(state: SupervisorState):
        return [Send("mission", {"application": a}) for a in state["applications"]]

    def run_mission(state: MissionInput, config) -> dict:
        app_id = state["application"]["id"]
        final = mission.invoke({"application": state["application"]}, config)
        final = {k: v for k, v in final.items() if k != "__interrupt__"}
        return {"missions": {app_id: final}}

    def batch_approve(state: SupervisorState) -> dict:
        audit("batch_approve", "enter")
        summary = summary_markdown(state.get("missions") or {})
        if deps.recorder.mode == "replay":
            def missing():
                raise ReplayMismatch("no recorded batch approval")
            decision = deps.recorder.call("approval", "batch", missing)
        else:
            decision = interrupt({"mission_id": "batch", "proposal": summary})
            if deps.recorder.mode == "record":
                deps.recorder.call("approval", "batch", lambda: decision)
        kind = decision.get("decision") if isinstance(decision, dict) else None
        audit("batch_approve", "result", {"decision": kind})
        if kind == "approve":
            return {"batch_approval": decision}
        if kind == "reject":
            return {"batch_approval": decision, "batch_status": "rejected"}
        audit("batch_approve", "error", {"error": f"invalid decision {decision!r}"[:300]})
        return {"batch_approval": decision if isinstance(decision, dict) else {"raw": repr(decision)},
                "batch_status": "needs_human"}

    def batch_overview(state: SupervisorState) -> dict:
        audit("batch_overview", "enter")
        md = f"# Batch overview {deps.run_id}\n\n" + summary_markdown(state.get("missions") or {})
        url = deps.workspace.create_report_page(f"Batch overview {deps.run_id}", md)
        audit("batch_overview", "result", {"workspace_url": url})
        return {"batch_url": url, "batch_status": "done"}

    g = StateGraph(SupervisorState)
    g.add_node("start", start)
    g.add_node("mission", run_mission, input_schema=MissionInput)
    g.add_node("batch_approve", batch_approve)
    g.add_node("batch_overview", batch_overview)
    g.add_edge(START, "start")
    g.add_conditional_edges("start", fan_out, ["mission"])
    g.add_edge("mission", "batch_approve")
    g.add_conditional_edges("batch_approve", lambda s: END if s.get("batch_status") else "batch_overview",
                            ["batch_overview", END])
    g.add_edge("batch_overview", END)
    return g.compile(checkpointer=checkpointer)
