"""CLI: python -m lab.cli run --apps 002,003,004 --mode fake --auto-approve"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from lab.demo_model import RuleBasedChatModel
from lab.domain import load_applications
from lab.graph.mission import Deps
from lab.graph.supervisor import build_supervisor, resume_map
from lab.harness.audit import AuditLog
from lab.harness.limits import Budget
from lab.harness.recorder import Recorder, RecordingChatModel
from lab.skills import load_skills
from lab.workspace.factory import make_workspace
from lab.workspace.local import LocalAdapter

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def lab_root() -> Path:
    """Directory holding skills/ and data/. LAB_ROOT overrides the source checkout (used in the container)."""
    return Path(os.environ.get("LAB_ROOT") or DEFAULT_ROOT)


ROOT = lab_root()  # import-time value, kept for compatibility


class NoLiveModel:
    last_usage = {"input_tokens": 0, "output_tokens": 0}

    def invoke_json(self, system, user, schema):
        raise RuntimeError("live model called during replay")


def norm_app(a: str) -> str:
    a = a.strip()
    return a if a.startswith("app-") else f"app-{a.zfill(3)}"


def _ask(item) -> dict:
    v = item.value
    print(f"\n[{v['mission_id']}] proposal:\n{json.dumps(v['proposal'], indent=2) if not isinstance(v['proposal'], str) else v['proposal']}")
    ans = input("approve? [y/n] ").strip().lower()
    return {"decision": "approve" if ans in ("y", "yes") else "reject"}


def _execute(run_id, ids, by_id, model, recorder, workspace, audit_path, decide=None, budget=None,
             decide_all=None) -> dict:
    """Build the supervisor graph and run it to completion.

    Interrupts are resolved with decide(item) per item, or decide_all(pending) -> {mission_id: decision}.
    """
    audit = AuditLog(audit_path)
    deps = Deps(model=model, judge=model, skills=load_skills(lab_root() / "skills"), workspace=workspace,
                audit=audit, recorder=recorder, budget=budget or Budget(200_000, 200), run_id=run_id)
    graph = build_supervisor(deps, checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": run_id}}
    out = graph.invoke({"applications": [by_id[i] for i in ids]}, cfg)
    while out.get("__interrupt__"):
        pending = out["__interrupt__"]
        decisions = (decide_all(pending) if decide_all is not None
                     else {it.value["mission_id"]: decide(it) for it in pending})
        out = graph.invoke(Command(resume=resume_map(pending, decisions)), cfg)
    return out


def summarize(out: dict) -> dict:
    missions = {}
    for app_id, m in sorted((out.get("missions") or {}).items()):
        res = m.get("result") or {}
        rep = m.get("report") or {}
        missions[app_id] = {
            "status": m.get("status") or "unknown",
            "recommendation": res.get("recommendation"),
            "score": rep.get("score"),
            "flags": res.get("flags") or [],
            "attempts": m.get("attempts"),
            "workspace_url": m.get("workspace_url"),
        }
    return {"missions": missions, "batch_status": out.get("batch_status"), "batch_url": out.get("batch_url")}


def recorded_decisions(audit_file: Path) -> dict[str, dict]:
    """Last recorded approval decision per mission from a recorded audit log."""
    out: dict[str, dict] = {}
    if audit_file.is_file():
        for line in audit_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("node") in ("approve", "batch_approve") and r.get("event") == "result":
                d = (r.get("payload") or {}).get("decision")
                if d in ("approve", "reject"):
                    out[r["mission_id"]] = {"decision": d}
    return out


def run_replay(run_id: str, runs_dir: Path, workspace_dir: Path, audit_path: Path) -> dict:
    """Re-run the real graph against a recording (no live model, local workspace, recorded approvals)."""
    runs = Path(runs_dir)
    meta = json.loads((runs / f"{run_id}.meta.json").read_text(encoding="utf-8"))
    ids = list(meta["apps"])
    by_id = {a.id: a for a in load_applications(lab_root() / "data" / "applications")}
    recorder = Recorder("replay", runs / f"{run_id}.jsonl")
    model = RecordingChatModel(NoLiveModel(), recorder)
    decisions = recorded_decisions(runs / f"{run_id}.audit.jsonl")
    out = _execute(run_id, ids, by_id, model, recorder, LocalAdapter(Path(workspace_dir)), audit_path,
                   decide=lambda it: decisions.get(it.value["mission_id"], {"decision": "approve"}))
    return summarize(out)


def _run(args) -> int:
    mode = args.mode
    if mode == "replay" and not args.run_id:
        raise SystemExit("--run-id is required for replay")
    run_id = args.run_id or datetime.now().strftime("run-%Y%m%d-%H%M%S")
    runs = Path(args.runs_dir)
    meta: dict = {}
    if mode == "replay":
        for suffix in (".jsonl", ".meta.json"):
            if not (runs / f"{run_id}{suffix}").is_file():
                raise SystemExit(f"replay needs {runs / (run_id + suffix)}, which does not exist")
        meta = json.loads((runs / f"{run_id}.meta.json").read_text(encoding="utf-8"))
        if args.apps is None:
            ids = list(meta["apps"])
        else:
            ids = [norm_app(a) for a in args.apps.split(",") if a.strip()]
            if ids != list(meta["apps"]):
                raise SystemExit(f"--apps {ids} differ from recorded apps {meta['apps']}")
    else:
        ids = [norm_app(a) for a in (args.apps or "002,003,004").split(",") if a.strip()]
    by_id = {a.id: a for a in load_applications(lab_root() / "data" / "applications")}
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise SystemExit(f"unknown applications: {unknown}")
    model_kind = meta.get("model") if mode == "replay" else (args.model or ("openai" if mode == "record" else "rule"))
    if mode == "replay":
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        audit_path = runs / "replays" / f"{run_id}-{stamp}.audit.jsonl"
    else:
        runs.mkdir(parents=True, exist_ok=True)
        audit_path = runs / f"{run_id}.audit.jsonl"
    recorder = Recorder({"fake": "off"}.get(mode, mode), runs / f"{run_id}.jsonl")
    if mode == "replay":
        inner = NoLiveModel()
    elif model_kind == "rule":
        inner = RuleBasedChatModel()
    else:
        from lab.harness.model import OpenAIChatModel
        inner = OpenAIChatModel()
    model = RecordingChatModel(inner, recorder)
    if os.getenv("NOTION_TOKEN") and os.getenv("NOTION_DATABASE_ID"):
        workspace = make_workspace()
    else:
        workspace = LocalAdapter(Path(args.workspace_dir))
    if mode != "replay":
        (runs / f"{run_id}.meta.json").write_text(json.dumps({
            "run_id": run_id, "apps": ids, "model": model_kind,
            "created": datetime.now(timezone.utc).isoformat()}, indent=2), encoding="utf-8")
    out = _execute(run_id, ids, by_id, model, recorder, workspace, audit_path, decide=(
        (lambda it: {"decision": "approve"}) if args.auto_approve else _ask))
    print(f"run_id: {run_id}")
    print("| application | status | recommendation | score |")
    print("|---|---|---|---|")
    for app_id, m in sorted((out.get("missions") or {}).items()):
        rec = (m.get("result") or {}).get("recommendation", "")
        sc = (m.get("report") or {}).get("score")
        print(f"| {app_id} | {m.get('status') or 'unknown'} | {rec} | {'' if sc is None else f'{sc:.2f}'} |")
    print(f"batch_status: {out.get('batch_status')}")
    return 0 if out.get("batch_status") == "done" else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lab.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--apps", default=None, help="default 002,003,004 (replay: from meta)")
    r.add_argument("--mode", choices=["fake", "record", "replay"], default="fake")
    r.add_argument("--model", choices=["rule", "openai"], default=None)
    r.add_argument("--run-id", default=None)
    r.add_argument("--auto-approve", action="store_true")
    r.add_argument("--runs-dir", default="runs")
    r.add_argument("--workspace-dir", default="out")
    args = p.parse_args(argv)
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
