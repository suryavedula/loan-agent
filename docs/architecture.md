# Architecture

## Supervisor fan-out

The supervisor receives a batch of applications and starts one mission subgraph per application with LangGraph `Send`. Missions run in parallel with separate state. A join collects the results, then a batch approval gate guards the overview write.

```mermaid
flowchart TD
    START([start]) --> ST[start: load applications]
    ST -->|Send application A| MA[mission A]
    ST -->|Send application B| MB[mission B]
    ST -->|Send application C| MC[mission C]
    MA --> JOIN[join results]
    MB --> JOIN
    MC --> JOIN
    JOIN --> BA{{batch_approve: interrupt}}
    BA -->|approved| BO[batch_overview: write report page]
    BA -->|rejected or error| END1([end])
    BO --> END2([end])
```

## Mission loop

Each mission is a small state machine. Any node can end the mission early by setting a terminal status.

```mermaid
stateDiagram-v2
    [*] --> plan
    plan --> implement
    implement --> review
    review --> implement: score below threshold (retry, max 3 attempts)
    review --> approve: score at or above threshold
    review --> needs_human: retries exhausted
    implement --> needs_human: malformed output
    approve --> overview: approved or edited and re-checked
    approve --> rejected: human rejects
    approve --> needs_human: edit fails deterministic checks
    overview --> done
    plan --> budget_exceeded: budget hit
    implement --> budget_exceeded: budget hit
    review --> budget_exceeded: budget hit
    needs_human --> [*]
    rejected --> [*]
    budget_exceeded --> [*]
    done --> [*]
```

## Harness layers

```mermaid
flowchart TB
    subgraph Graph[Graph layer: supervisor and mission nodes]
        N[Nodes]
    end
    subgraph Harness[Harness layer]
        MW[Model wrapper]
        BU[Budget: tokens and tool calls]
        AU[Audit log: append-only JSONL]
        RC[Recorder: record or replay]
        SK[Skill loader]
    end
    subgraph Rubric[Quality layer]
        DC[Deterministic checks]
        LJ[LLM judge]
    end
    subgraph Workspace[Workspace layer]
        AD[WorkspaceAdapter]
        NM[Notion via MCP]
        LO[Local markdown]
    end
    N --> MW --> RC
    N --> BU
    N --> AU
    N --> SK
    N --> DC --> LJ
    N --> AD
    AD --> NM
    AD --> LO
```

## Record and replay

```mermaid
flowchart LR
    subgraph Record
        G1[Real graph] --> RM[Recording model wrapper]
        RM --> API[(OpenAI)]
        RM --> F[(runs/ID.jsonl)]
        G1 --> AL1[(audit log)]
        G1 --> DEC[approval decisions]
    end
    subgraph Replay
        F --> RP[Replay recorder]
        DEC2[recorded decisions] --> G2
        RP --> G2[Same real graph]
        G2 --> SSE[SSE stream to UI]
        G2 --> AL2[(new audit log per session)]
    end
```

In replay the live model is replaced by one that raises if called, so a replay can never spend money. A mismatch between the graph's request and the recording raises `ReplayMismatch`.

## Sequence: one batch, end to end

How a batch of three applications moves through the system, including the human approval gates. Missions run in parallel; the diagram shows one mission in detail.

```mermaid
sequenceDiagram
    autonumber
    actor Reviewer as Human reviewer
    participant UI as Web page
    participant API as FastAPI app
    participant Sup as Supervisor graph
    participant M as Mission subgraph
    participant LLM as Model (via harness)
    participant Rub as Review rubric
    participant WS as Workspace adapter
    participant Log as Audit log

    Reviewer->>UI: Pick applications, start run
    UI->>API: POST /api/live (passcode)
    API->>Sup: invoke(applications)
    Sup->>Log: start
    par one mission per application
        Sup->>M: Send(application)
        M->>LLM: Plan: choose skills
        LLM-->>M: MissionPlan
        M->>Log: plan result
        loop up to 3 attempts
            M->>LLM: Implement: triage with skills + feedback
            LLM-->>M: TriageResult (flags, recommendation)
            M->>Rub: score(result)
            Rub->>Rub: deterministic checks (citations, schema, wording)
            Rub->>LLM: judge (only if checks pass)
            LLM-->>Rub: JudgeVerdict
            Rub-->>M: RubricReport (score, passed, feedback)
            M->>Log: review result
        end
        M->>API: interrupt: approval needed
        API-->>UI: SSE approval_needed
        Reviewer->>UI: Approve / Return
        UI->>API: POST /api/approve
        API->>M: resume(decision)
        alt approved
            M->>WS: upsert status + report page
            WS-->>M: workspace URL
        else returned
            M->>M: status = rejected (nothing written)
        end
        M->>Log: approve / overview
    end
    Sup->>API: interrupt: batch approval needed
    API-->>UI: SSE approval_needed (batch)
    Reviewer->>UI: Approve batch
    UI->>API: POST /api/approve (batch)
    API->>Sup: resume(decision)
    Sup->>WS: batch overview page
    Sup->>Log: batch_overview
    API-->>UI: SSE done (summary)
```

## Sequence: replay of a recorded run

Replay re-runs the real graph, but every model answer and human decision comes from the recording, so it costs nothing and needs no approvals.

```mermaid
sequenceDiagram
    autonumber
    actor Visitor
    participant UI as Web page
    participant API as FastAPI app
    participant Sup as Supervisor + missions
    participant Rec as Recorder (replay mode)
    participant Log as Session audit file

    Visitor->>UI: Choose recorded run, press Replay
    UI->>API: POST /api/replay/{run_id}
    API->>Sup: run graph in background thread
    API-->>UI: session_id
    UI->>API: GET /api/stream/{session_id} (SSE)
    loop every node
        Sup->>Rec: model call / approval lookup
        Rec-->>Sup: recorded answer (no live model)
        Sup->>Log: audit event
        API->>Log: tail file
        API-->>UI: SSE node event
    end
    alt recording matches
        API-->>UI: SSE done (summary)
    else recording missing or mismatched
        API-->>UI: SSE error (generic message)
    end
```

## Decision log

| Decision | Reason |
|---|---|
| LangGraph | Explicit graph that can be drawn, tested and checkpointed; model-agnostic. |
| Review and approval as separate gates | Automated quality control and human accountability answer different questions. |
| Deterministic checks before the judge | Cheap, repeatable, and not open to persuasion. |
| Retry bounded at 3 attempts, then `needs_human` | Prevents loops that burn budget; escalates instead of shipping weak output. |
| Recommendations limited to proceed, request_info, escalate | The agent supports a decision; it never makes one. |
| Replay re-runs the real graph | The hosted demo proves the graph runs, not just a stored transcript. |
| Workspace adapter | Swap Notion for another tool by adding one class. |
| Notion MCP server pinned and pre-installed in the image | Reproducible behaviour and no download at first call. |
| Skills as markdown | Procedures are reviewable and versioned like code. |
| Budgets on tokens and tool calls | Bounded cost per run. |
