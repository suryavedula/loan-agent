---
title: Loan Agent
emoji: 🧭
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# Loan Agent

A small LangGraph prototype that triages fictional loan applications. Each application goes through a **Plan → Implement → Review → Approve → Overview** loop. A review step scores the work against an explicit rubric and can send it back for another attempt. A human approval gate sits in front of every write to the workspace. Several applications run as parallel, isolated missions under one supervisor.

What it demonstrates:

- an agent loop with a review gate (bounded retries) and a human approval gate
- parallel missions with separate state, fanned out and joined by a supervisor
- an append-only audit trail of every decision, model call and write
- record/replay: real model runs are recorded once, then replayed through the real graph for free
- a workspace adapter, with an MCP-backed Notion implementation and a local one
- analysis procedures stored as versioned markdown skills

All applicants and documents are synthetic. The agent only recommends `proceed`, `request_info` or `escalate`. It never approves or declines anything.

## Try it

Hosted demo (replay mode, no API cost): `https://huggingface.co/spaces/<your-user>/loan-agent-lab`

Locally:

```bash
pip install -e .
python -m lab.cli run --mode fake --auto-approve   # full loop with a rule-based model, no API key
uvicorn app.main:app                               # web UI at http://127.0.0.1:8000
```

The web UI lists the recorded runs in `runs/`, replays one through the real graph and streams each step, score, approval and audit entry.

## Architecture

```mermaid
flowchart LR
    S[Supervisor] -->|Send, one per application| M1[Mission A]
    S -->|Send| M2[Mission B]
    S -->|Send| M3[Mission C]
    M1 & M2 & M3 --> J[Join]
    J --> BA{{Batch approval}}
    BA --> BO[Batch overview]
    subgraph Mission
        direction LR
        P[Plan] --> I[Implement] --> R[Review] --> A{{Approve}} --> O[Overview]
        R -. below threshold, retry .-> I
    end
    BO --> W[(Workspace adapter)]
    O --> W
    W --> N[Notion via MCP]
    W --> L[Local markdown]
    H[Harness: model wrapper, budget, audit log, recorder] -.-> Mission
```

More detail, including the state machine and the record/replay flow, is in [docs/architecture.md](docs/architecture.md).

More diagrams, including sequence diagrams for a full batch with human approvals and for replay, are in [docs/architecture.md](docs/architecture.md).

## Design decisions

**Review and approval are separate gates.** Review is automated and answers "is this output well-formed and consistent with the data?". Approval is a person and answers "should this be written to the workspace?". A passing score never skips the human. A failing score retries (up to two retries); if it still fails, the mission stops as `needs_human` rather than shipping weak output.

**Deterministic checks run before the LLM judge.** Flags must cite documents that exist, output must match the schema, the recommendation must be in the allowed set, and approve/decline language is rejected. These are cheap, repeatable and cannot be talked around. The LLM judge only scores what rules cannot: whether the reasoning follows the plan and the data.

**Record/replay.** Model and workspace responses from a real run are recorded. Replay re-runs the actual LangGraph with those recordings injected, so the hosted demo exercises the real graph at zero cost and without exposing an API key. The same mechanism makes tests deterministic.

**A workspace adapter.** The graph talks to a `WorkspaceAdapter` (`upsert_application_status`, `create_report_page`). Notion over MCP and a local markdown writer are two implementations; Jira or Confluence would be a third class, with no graph changes.

**Guardrails.**
- The only recommendations are `proceed`, `request_info` and `escalate`. There is no automated approve or decline, and the rubric rejects such language.
- Every write to the workspace waits for a human decision. Edited output re-runs the deterministic checks.
- Budgets cap tokens and tool calls per run; exceeding one ends the mission as `budget_exceeded`.
- Every node entry, model call, score, decision and write is appended to a JSONL audit log.
- Replay sessions are bounded in number and lifetime, and run ids are allowlisted.

## Project layout

```
app/        FastAPI app and static single-page UI (SSE streaming)
lab/
  graph/     supervisor, mission subgraph, prompts, state
  harness/   model wrapper, budget limits, audit log, recorder
  workspace/ adapter interface, local adapter, Notion MCP adapter
  rubric.py  deterministic checks and scoring
  skills.py  skill loader
  cli.py     run / record / replay from the command line
skills/     markdown skills (affordability, document consistency, missing docs)
data/       synthetic applications and documents
runs/       recorded runs used for replay
docs/       architecture notes
tests/      pytest suite
```

## Configuration

Copy `.env.example` to `.env`. All values are optional for replay and fake mode.

| Variable | Purpose |
|---|---|
| `OPENAI_API_KEY` | Needed only to record real runs |
| `MODEL_NAME` | OpenAI model, default `gpt-4o-mini` |
| `NOTION_TOKEN` | Notion integration token; with `NOTION_DATABASE_ID` selects the Notion adapter |
| `NOTION_DATABASE_ID` | Target database for status rows |
| `NOTION_PARENT_PAGE_ID` | Parent page for report pages |
| `LIVE_PASSCODE` | Web app: enables live mode; callers send it as the `X-Passcode` header (unset = live mode disabled, 403) |
| `LIVE_MAX_FAILS` | Web app live mode: wrong-passcode attempts allowed per client IP in a sliding 60 s window before 429 (default 5); a global cap of `LIVE_GLOBAL_MAX_FAILS` (default 30) per 60 s applies to all clients |
| `LIVE_GLOBAL_MAX_FAILS` | Web app live mode: global wrong-passcode cap per 60 s, default 30 |
| `LIVE_MODEL` | Web app live mode: `openai` (default when `OPENAI_API_KEY` is set) or `rule` (default otherwise) |
| `LIVE_MAX_TOKENS` | Web app live mode: token budget per run, default 60000 |
| `LIVE_DAILY_TOKENS` | Web app live mode: tokens per day across live runs, default 300000 |
| `LIVE_DAILY_RUNS` | Web app live mode: live runs per day, default 20 |
| `LIVE_APPROVAL_TIMEOUT_S` | Web app live mode: seconds to wait for each round of approvals before the run ends with an error, default 900 |
| `WORKSPACE_DIR` | Output folder for the local adapter, default `out` |
| `LAB_ROOT` | Directory containing `skills/` and `data/`; defaults to the source checkout (the Docker image sets `/app`) |
| `SESSION_TTL_S` | Web app: seconds a finished replay session is kept, default 600 |
| `MAX_REPLAY_SESSIONS` | Web app: concurrent replay sessions allowed, default 4 |
| `REPLAY_DELAY_MS` | Web app: pause between streamed events, default 400 |

Without Notion variables the local adapter writes markdown files under `WORKSPACE_DIR`.

Notion setup:

1. Create an internal integration at notion.so/profile/integrations and copy its token into `NOTION_TOKEN`.
2. Create a page for reports and share it with the integration (page menu, Connections). Put its id in `NOTION_PARENT_PAGE_ID`.
3. Create a database with properties `Name` (title), `Status` (select), `Recommendation` (select), `Risk flags` (text) and `Review score` (number). Share it with the integration and put its id in `NOTION_DATABASE_ID`.

The adapter starts the official Notion MCP server (`@notionhq/notion-mcp-server`, version pinned in `lab/workspace/notion_mcp.py`) through `npx`, so Node.js is required for Notion mode.

## Recording real runs

```bash
export OPENAI_API_KEY=...
python -m lab.cli run --mode record --model openai --apps 002,003,004 --auto-approve --run-id demo-openai-1
```

Set a monthly spending limit on the OpenAI project first. A recording lands in `runs/` and appears in the web UI. Replay one from the CLI with `python -m lab.cli run --mode replay --run-id <id>`.

## Tests

```bash
pytest
```

The suite covers the rubric, graph routing (pass, retry then pass, retries exhausted, rejection, budget), adapters, the recorder, the CLI and the web app. It uses scripted fake models and needs no network.

## Live mode

Public visitors replay recordings. With `LIVE_PASSCODE` set, the owner can share the passcode so a trusted viewer can open "Live run (passcode)", pick 2–3 applications and press Start. The batch runs through the real graph (OpenAI or the rule-based model, see `LIVE_MODEL`) and pauses at each approval gate; the viewer clicks Approve or Return in each mission lane, then in the batch lane. The passcode stays in page memory only. Use a long random passcode, for example `python -c "import secrets;print(secrets.token_urlsafe(24))"`; failed attempts are rate limited (see `LIVE_MAX_FAILS`) but a short passcode is still guessable over time.

- `POST /api/live` with header `X-Passcode` and body `{"apps": ["002", "003", "004"]}` returns `{session_id, run_id}`. 403 if live mode is disabled, 401 for a wrong passcode, 409 if a live run is active, 429 when the daily cap is reached or too many wrong passcodes were sent (also applies to `/api/approve`).
- `POST /api/approve/{session_id}` with the same header and body `{"mission_id": "app-002" | "batch", "decision": "approve" | "reject" | "edit", "result"?: {...}}`. 404 for an unknown session, 409 if that mission is not awaiting approval.
- `GET /api/stream/{session_id}` streams the same events as a replay; `approval_needed` carries `{proposal, score}`.
- Each run is recorded to `runs/live/<run_id>.jsonl` with its `.audit.jsonl` and `.meta.json`; copy the three files into `runs/` to keep a good run as a demo. Daily usage is tracked in `runs/live/.daily.json`.

## Limitations

- Fictional data only. Nothing here assesses real credit risk.
- A demo, not a service: no authentication, multi-tenancy or horizontal scaling.
- Live mode is passcode-gated and allows one live run at a time; public visitors only see replays.
- The rule-based model used for fake runs exists to exercise the loop, not to show model quality.

## License

MIT
