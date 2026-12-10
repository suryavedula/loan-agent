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
