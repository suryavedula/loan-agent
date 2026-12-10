# Loan Agent Lab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A LangGraph prototype that triages 2–3 synthetic loan applications in parallel through a Plan → Implement → Review → Approve → Overview loop, with audit trail, rubric scoring, markdown skills, Notion via MCP, a FastAPI/SSE web UI, and a free hosted replay demo.

**Architecture:** Supervisor graph fans out mission subgraphs with `Send`, joins into a batch overview. A harness layer (model wrapper, tool registry, limits, audit) sits under every node; all model/tool/approval I/O passes through a recorder so runs can be replayed through the real graph. Workspace writes go through a `WorkspaceAdapter` (Local, Notion MCP).

**Tech Stack:** Python 3.12, langgraph, langchain-openai, langchain-mcp-adapters, pydantic v2, FastAPI, sse-starlette, pytest; Node 20 for `@notionhq/notion-mcp-server`; Docker on Hugging Face Spaces.

**Spec:** `docs/superpowers/specs/2026-12-10-loan-agent-lab-design.md`

## Global Constraints

- No employer, person or "built for <audience>" wording anywhere public (code, README, docs, UI, commit messages).
- All loan data synthetic and labelled "fictional" in data files and UI.
- Recommendation ∈ {`proceed`, `request_info`, `escalate`}; never approve/decline language.
- No workspace write without an approval decision (per mission + batch overview).
- Review retries max 2; then status `needs_human`.
- Secrets only via env (`OPENAI_API_KEY`, `NOTION_TOKEN`, `NOTION_DATABASE_ID`, `LIVE_PASSCODE`); `.env` git-ignored, `.env.example` committed.
- Default model `gpt-4o-mini` via env `MODEL_NAME`.
- Priority: Tasks 1–9 must ship today; Task 10 next; Task 11 may slip.

## Review Focus

1. Model returns malformed JSON → node retries once with a repair prompt, then mission `needs_human` (Task 6 test `test_malformed_output_goes_needs_human`).
2. Risk flag cites a document that does not exist → deterministic check fails, score < threshold (Task 4 `test_flag_citing_missing_doc_fails`).
3. Replay file missing or recorded response exhausted → clear `ReplayMismatch` error shown in UI, no live call (Task 2 `test_replay_exhausted_raises`).
4. Notion not configured → falls back to `LocalAdapter` with a log line, never crashes (Task 5 `test_factory_falls_back_to_local`).
5. Budget cap reached mid-run → mission stops with `budget_exceeded`, audited (Task 2 `test_budget_exceeded`).

---

### Task 1: Scaffold, domain models, synthetic data

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `lab/__init__.py`, `lab/domain.py`, `data/applications/app-00{1..6}/application.json` + `docs/*.md`
- Test: `tests/test_domain.py`

**Interfaces:**
- Produces: `Application(id, applicant, amount_chf, term_months, monthly_income_chf, monthly_debt_chf, documents: dict[str,str])`; `RiskFlag(code, message, cites: list[str])`; `TriageResult(application_id, flags: list[RiskFlag], recommendation: Literal["proceed","request_info","escalate"], rationale: str)`; `load_applications(dir: Path) -> list[Application]`.

- [ ] Step 1: Write failing tests `test_loads_six_applications` (len==6, each has ≥1 document) and `test_recommendation_rejects_approve` (pydantic ValidationError for "approve").
- [ ] Step 2: Run `pytest tests/test_domain.py -v` → FAIL (import error).
- [ ] Step 3: Implement models + loader; create 6 apps: 001 clean, 002 income mismatch payslip vs form, 003 missing bank statement, 004 DTI > 40%, 005 clean, 006 two issues. Each JSON has `"fictional": true`.
- [ ] Step 4: Run tests → PASS.
- [ ] Step 5: `git init && git add -A && git commit -m "feat: domain models and synthetic applications"`

### Task 2: Harness — audit, limits, model wrapper, recorder

**Files:**
- Create: `lab/harness/audit.py`, `lab/harness/limits.py`, `lab/harness/model.py`, `lab/harness/recorder.py`
- Test: `tests/test_harness.py`

**Interfaces:**
- Produces:
  - `AuditLog(path: Path).write(run_id, mission_id, node, event: str, payload: dict) -> None` (append-only JSONL, adds ISO timestamp); `AuditLog.read(run_id) -> list[dict]`.
  - `Budget(max_tokens: int, max_tool_calls: int).charge(tokens=0, tool_calls=0)` raises `BudgetExceeded`.
  - `ChatModel` protocol: `invoke_json(system: str, user: str, schema: type[BaseModel]) -> BaseModel`; impls `OpenAIChatModel(model_name)`, `FakeChatModel(responses: list[dict|str])`.
  - `Recorder(mode: Literal["record","replay","off"], path: Path)`; `recorder.call(kind: str, key: str, fn: Callable[[], Any]) -> Any`; raises `ReplayMismatch` when replay has no entry.
  - `RecordingChatModel(inner: ChatModel, recorder: Recorder)`.

- [ ] Step 1: Tests: `test_audit_appends_and_reads`, `test_budget_exceeded`, `test_fake_model_returns_scripted`, `test_record_then_replay_same_output` (replay never calls inner), `test_replay_exhausted_raises`.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement. Recorder keys entries by `(kind, key, ordinal)`; OpenAI model uses `with_structured_output(schema)`.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: harness audit, budget, model wrapper, recorder`.

### Task 3: Skills

**Files:**
- Create: `skills/affordability-check.md`, `skills/document-consistency.md`, `skills/missing-docs.md`, `lab/skills.py`
- Test: `tests/test_skills.py`

**Interfaces:**
- Produces: `Skill(name, purpose, body)`; `load_skills(dir: Path) -> dict[str, Skill]` (front matter `name`, `purpose`).

- [ ] Step 1: Test `test_loads_three_skills_with_purpose`.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Write skills (purpose, inputs, steps, output schema: list of RiskFlag) + loader.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: markdown skills`.

### Task 4: Review rubric

**Files:**
- Create: `lab/rubric.py`
- Test: `tests/test_rubric.py`

**Interfaces:**
- Consumes: `Application`, `TriageResult`, `ChatModel`.
- Produces: `RubricReport(checks: dict[str,bool], judge_score: float|None, score: float, passed: bool, feedback: list[str])`; `deterministic_checks(app, result) -> dict[str,bool]` (keys `citations_valid`, `schema_valid`, `no_decision_language`); `score(app, result, judge: ChatModel|None, threshold: float=0.7) -> RubricReport`. Score = 0 if any deterministic check fails, else judge score (1.0 if judge None).

- [ ] Step 1: Tests `test_flag_citing_missing_doc_fails`, `test_decision_language_fails` (rationale containing "approved"), `test_all_pass_with_judge_08_passes`.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement; decision language regex `\b(approv(e|ed|al)|declin(e|ed))\b` case-insensitive.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: review rubric`.

### Task 5: Workspace adapters

**Files:**
- Create: `lab/workspace/base.py`, `lab/workspace/local.py`, `lab/workspace/notion_mcp.py`, `lab/workspace/factory.py`
- Test: `tests/test_workspace.py`

**Interfaces:**
- Produces: `WorkspaceAdapter` ABC: `upsert_application_status(app_id: str, status: str, result: TriageResult|None, score: float|None) -> str` (returns row URL/path), `create_report_page(title: str, markdown: str) -> str`. `LocalAdapter(out_dir)`, `NotionMcpAdapter(token, database_id)` (spawns `npx -y @notionhq/notion-mcp-server` via `langchain-mcp-adapters` stdio; maps to Notion tools). `make_workspace() -> WorkspaceAdapter`.

- [ ] Step 1: Tests `test_local_writes_status_and_page`, `test_factory_falls_back_to_local` (no env vars).
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement; Notion adapter not unit-tested (manual smoke in Task 9).
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: workspace adapters`.

### Task 6: Mission subgraph

**Files:**
- Create: `lab/graph/state.py`, `lab/graph/mission.py`, `lab/graph/prompts.py`
- Test: `tests/test_mission.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces: `MissionState` TypedDict(`application`, `plan`, `result`, `report`, `attempts`, `status`, `approval`, `workspace_url`); `Deps(model, judge, skills, workspace, audit, recorder, budget, run_id)`; `build_mission_graph(deps: Deps) -> CompiledGraph` with nodes `plan`, `implement`, `review`, `approve` (`interrupt({"proposal": ...})`, resume value `{"decision": "approve"|"reject"|"edit", "result"?: TriageResult}`), `overview`. Status values: `done`, `rejected`, `needs_human`, `budget_exceeded`.

- [ ] Step 1: Tests with `FakeChatModel` + `MemorySaver`: `test_pass_first_time_writes_workspace`, `test_review_retry_then_pass` (attempts==2), `test_retries_exhausted_needs_human` (no workspace write), `test_reject_no_write`, `test_edit_reruns_deterministic_checks`, `test_malformed_output_goes_needs_human`. Every test asserts audit has an event per visited node.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement. Routing after review: passed → approve; attempts<3 → implement (feedback in state); else needs_human → END.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: mission loop subgraph`.

### Task 7: Supervisor (parallel missions + batch overview)

**Files:**
- Create: `lab/graph/supervisor.py`
- Test: `tests/test_supervisor.py`

**Interfaces:**
- Produces: `build_supervisor(deps) -> CompiledGraph`; input `{"applications": list[Application]}` (2–3, else ValueError); fans out via `Send("mission", ...)`; reducer merges `missions: dict[str, MissionState]`; `batch_approve` (interrupt) then `batch_overview` writes one report page. `run_id` threaded through config.

- [ ] Step 1: Tests `test_three_missions_run_and_isolated` (each mission's result only references its own app id), `test_batch_overview_requires_approval`, `test_rejects_four_applications`.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: supervisor with parallel missions`.

### Task 8: CLI run + recording

**Files:**
- Create: `lab/cli.py`, `runs/.gitkeep`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `python -m lab.cli run --apps 002,003,004 --mode {fake,record,replay} --auto-approve` → prints run_id, writes `runs/<run_id>.jsonl` (recording) and `runs/<run_id>.audit.jsonl`.

- [ ] Step 1: Test `test_fake_run_end_to_end` (exit 0, audit file exists, 3 missions done).
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: Run → PASS. Then (needs owner's key) `python -m lab.cli run --mode record ...` twice; commit recordings.
- [ ] Step 5: Commit `feat: cli and recorded runs`.

### Task 9: Web app (FastAPI + SSE + UI), replay mode

**Files:**
- Create: `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/style.css`
- Test: `tests/test_app.py`

**Interfaces:**
- Produces: `GET /` UI; `GET /api/runs` list recorded runs; `POST /api/replay/{run_id}` → `{session_id}`; `GET /api/stream/{session_id}` SSE events `{type: node|audit|approval_needed|done|error, mission_id, node, payload}`; replay auto-applies recorded approvals. UI: one lane per mission showing Plan→Implement→Review→Approve→Overview chips, score badge, audit table, workspace links, "fictional data" banner.

- [ ] Step 1: Tests with TestClient: `test_lists_runs`, `test_replay_stream_emits_done`, `test_unknown_run_404`.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: Run → PASS; `uvicorn app.main:app` and visually check one replay.
- [ ] Step 5: Commit `feat: web ui with replay`.

### Task 10: Docs, Docker, Hugging Face Space (next)

**Files:**
- Create: `README.md`, `docs/architecture.md` (Mermaid: supervisor fan-out, mission loop, harness layers, adapter), `Dockerfile` (python:3.12-slim + nodejs, port 7860), HF Space README front matter (`sdk: docker`).

- [ ] Step 1: `docker build -t lab . && docker run -p 7860:7860 lab` → replay works at localhost:7860.
- [ ] Step 2: Grep check: `grep -riE "<employer>|<person>|built for" .` returns nothing (owner supplies terms locally).
- [ ] Step 3: Owner pushes to GitHub + HF Space, sets secrets.
- [ ] Step 4: Commit `docs: readme, architecture, docker`.

### Task 11: Live mode (last, may slip)

**Files:**
- Modify: `app/main.py`, `app/static/app.js`
- Test: `tests/test_live.py`

**Interfaces:**
- Produces: `POST /api/live` with header `X-Passcode` → 401 if mismatch, 409 if a live run active; approvals via `POST /api/approve/{session_id}` `{mission_id|"batch", decision, result?}` resuming the checkpoint; per-run `Budget` + daily token cap in `runs/.daily.json`.

- [ ] Step 1: Tests `test_wrong_passcode_401`, `test_second_live_run_409`, `test_daily_cap_blocks`.
- [ ] Step 2–4: Implement, run → PASS.
- [ ] Step 5: Commit `feat: passcode live mode`.
