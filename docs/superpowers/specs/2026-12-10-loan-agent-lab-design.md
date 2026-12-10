# Loan Agent Lab — Design

Date: 2026-12-10 · Author: Surya Vedula 

## 1. Intent and why

A small, public prototype that shows **Surya can design agent systems**.
It turns a set of agent-engineering topics into working code: a Plan → Implement → Review →
Overview loop ("loop engineering"), 2–3 parallel missions, a personal harness, MCP
integration with a knowledge/work tool, reusable analysis skills, in the digital-loans domain.

The product is the **design**: architecture, guardrails, auditability, quality checks.
Code is lean but clean enough to imagine scaling to a team.

Delivery: a **public GitHub repo** + a **hosted demo on a free-tier cloud**.

## 2. Goals

- G1. A visible agent loop: Plan → Implement → Review → Overview, with Review able to send
  work back to Implement (bounded retries).
- G2. 2–3 missions run in parallel and stay isolated (own state, own tool permissions).
- G3. Guardrails for a regulated setting: human approval before any write to the workspace,
  an append-only audit trail of every agent decision/tool call, per-mission tool allowlists.
- G4. Built-in quality checks: Review scores output against explicit rules and the score is shown.
- G5. MCP integration with **Notion** (official Notion MCP server) behind a swappable
  `WorkspaceAdapter` interface (Jira/Confluence possible later via another adapter).
- G6. Reusable **skills**: analysis procedures stored as versioned markdown files the agent loads.
- G7. A hosted web page where a visitor can watch a run step by step, including the audit trail.
- G8. A README with an architecture diagram and short design notes explaining the "why".

## 3. Non-goals

- Real credit scoring, real customer data, or any real company's systems/data.
- Production hardening (multi-tenant auth, HA, scaling).
- A polished product UI.
- Supporting many models/providers out of the box (one default, abstracted).

## 4. Anti-goals (failure even if it "works")

- Looks like a generic chatbot demo with no visible architecture or guardrails.
- Any agent can write to Notion without an approval step.
- Public demo can burn the owner's API credit.
- Any public mention of a target employer, person, or "built for" audience (repo, README, docs, UI).

## 5. Constraints

- Python, **LangGraph** (chosen by Surya over Claude Agent SDK and a from-scratch loop).
- Free tiers only: hosting (Hugging Face Spaces, Docker) and Notion free workspace.
- LLM calls cost money → **replay mode** (public, free: replays recorded real runs) and
  **live mode** (behind a passcode the owner shares privately).
- Synthetic loan applications only, clearly labelled fictional.
- Must be completed in one day. Priority order:
  1. Must: loop, 2–3 parallel missions, review scoring, approval gate, audit trail, Notion + local adapter, tests, README — running locally.
  2. Next: hosted demo on HF Spaces in replay mode.
  3. Last (may slip): live mode with passcode.

## 6. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| A. Claude Agent SDK | Native harness, subagents, skills, MCP; tied to one vendor | Not chosen |
| **B. LangGraph** | Explicit, diagrammable graph; model-agnostic; MCP/skills are add-ons | **Chosen by Surya** |
| C. From scratch | Purest first-principles story; ~2× code, rebuilds framework features | Not chosen |

Workspace: Atlassian (Jira + Confluence) replaced by **Notion** at Surya's request — one free
workspace covers both the board (database) and docs (pages). Kept behind an adapter so
the Atlassian swap is one class.

## 7. Design

### 7.1 Domain (thin, synthetic)
- ~6 fictional loan applications (JSON + a couple of attached "documents" as text/markdown:
  payslip, ID summary, bank statement summary). Some deliberately contain issues
  (income mismatch, missing document, high debt-to-income).
- A mission = "triage one application": produce risk flags, each citing a source document,
  plus a recommendation (`proceed` / `request_info` / `escalate`). Never an approve/decline.

### 7.2 Graph (LangGraph)
Outer **supervisor graph**: takes a batch of 2–3 applications, fans out one **mission
subgraph** per application in parallel (LangGraph `Send`), then joins into a batch overview.

Mission subgraph nodes:
1. **Plan** — reads application, selects skills, writes a step plan.
2. **Implement** — executes plan with allowed tools (read docs, compute ratios, apply skills).
3. **Review** — scores output against a rubric (7.5). Below threshold → back to Implement
   with feedback, max 2 retries; still failing → mark `needs_human`.
4. **Approval gate** — LangGraph `interrupt()`; human approves/edits/rejects the proposed
   Notion write. In replay mode the recorded decision is replayed.
5. **Overview** — writes Notion row update + overview page via the WorkspaceAdapter.

State: typed (Pydantic) per mission; checkpointed (SQLite checkpointer) so runs can pause
at the gate and resume.

### 7.3 Harness
- `harness/` holds: tool registry, per-mission tool allowlist, model wrapper (default
  OpenAI via `langchain-openai`, swappable), retry/timeout/budget limits (max tokens and
  max tool calls per mission), and the audit logger.
- **Audit trail**: append-only JSONL per run (timestamp, mission, node, input hash, output,
  tool calls, model, tokens, reviewer score, human decision). Shown in the UI.

### 7.4 Skills
- `skills/*.md` — e.g. `affordability-check.md`, `document-consistency.md`,
  `missing-docs.md`. Each: purpose, inputs, steps, output schema. Plan node picks skills;
  Implement injects the chosen skill text into the prompt. Versioned in git.

### 7.5 Review rubric (quality checks)
Deterministic checks first, then an LLM judge:
- Every risk flag cites an existing document (deterministic).
- Output matches schema; recommendation in allowed set (deterministic).
- No approve/decline language (deterministic).
- LLM judge: plan followed, reasoning consistent with data (score 0–1).
Overall score shown per mission; threshold configurable.

### 7.6 Workspace (Notion via MCP)
- `WorkspaceAdapter` interface: `upsert_application_status()`, `create_report_page()`.
- `NotionMcpAdapter` uses the official Notion MCP server through `langchain-mcp-adapters`.
- A `LocalAdapter` (writes markdown files) for tests and for when Notion isn't configured.
- Notion setup: one database "Loan Applications" (Name, Status, Risk flags, Recommendation,
  Review score, Report link) + report pages. Setup steps in README.

### 7.7 Web app and hosting
- FastAPI backend; single-page HTML/JS frontend (no framework) streaming node events via SSE.
- Views: mission lanes side by side showing the loop progress; review score; approval
  buttons (live mode); audit trail table; link to Notion page.
- **Replay mode** (default, public): plays recorded runs from `runs/*.jsonl`.
- **Live mode**: passcode-gated; uses owner's API key from env secrets; hard budget cap.
- Deploy: Docker image on Hugging Face Spaces (free). Secrets via Space settings.

### 7.8 Repo layout
```
loan-agent-lab/
  README.md            # pitch, diagram, design notes, how to run
  docs/architecture.md # Mermaid diagrams + decision log
  app/                 # FastAPI + static UI
  graph/               # supervisor + mission subgraph
  harness/             # tools, model wrapper, limits, audit
  skills/              # markdown skills
  workspace/           # adapter interface, Notion MCP, local
  data/applications/   # synthetic applications
  runs/                # recorded runs for replay
  tests/               # pytest: rubric checks, graph routing, adapters
  Dockerfile
```

### 7.9 Testing
- Unit tests for deterministic rubric checks and adapters.
- Graph tests with a fake model (scripted responses) covering: pass first time,
  review-retry-then-pass, retry-exhausted → needs_human, approval reject.
- One recorded live run per sample batch committed for replay.

## 8. Decided by Surya
- Goal: show he can design agent systems.
- No employer/person names and no "built for" framing anywhere public.
- Deadline: complete today (2026-12-10).
- Showcase: public GitHub repo + free-tier hosted demo.
- Framework: LangGraph.
- Workspace: Notion instead of Atlassian.

## 9. Claude's calls (correctable)
- Python 3.12, FastAPI, plain HTML/JS UI, SSE.
- Hugging Face Spaces (Docker) for hosting.
- Default model OpenAI via langchain-openai (owner has an OpenAI key), behind a swappable model wrapper.
- Replay mode public, live mode passcode-gated, budget caps.
- SQLite checkpointer; JSONL audit log.
- Recommendations limited to proceed / request_info / escalate (no automated decisions).
- Working name "Loan Agent Lab"; repo under Surya's GitHub account.

### Settled after builder check (Claude's calls)
- **Replay = real graph, recorded I/O.** The model wrapper, tool registry and approval gate
  record responses; replay re-runs the actual LangGraph with those recordings injected
  (proves the graph really runs). UI events are derived, not stored separately.
- **Notion MCP:** local official server (`@notionhq/notion-mcp-server`, integration token as
  secret), so the Docker image includes Node. Replay never calls Notion; it shows links to
  report pages that are published publicly from the demo workspace.
- **Live mode:** passcode holder is the approver via UI buttons that resume `interrupt()`
  (checkpoint keyed by run id). One live run at a time. Caps: per-run token budget and a
  daily spend cap. Fixed sample applications only, no uploads.
- **Approvals:** one per mission write + one for the batch overview write. Human may edit
  flags/recommendation/text; edited output re-runs deterministic rubric checks only, no LLM retry.

## 10. Left to the builder
- Exact prompts, rubric thresholds, UI styling, synthetic data details, library versions.
