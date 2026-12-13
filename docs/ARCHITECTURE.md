# Architecture

## Overview

```mermaid
flowchart LR
    subgraph UI["Streamlit app (app/)"]
        P[4 pages + floating assistant] --> S[state.py<br/>session, simulated roles, AI runtime, limits]
    end
    subgraph Core["Domain package (src/apfi/)"]
        SV[services.py<br/>Environment · Session]
        EX[extract/<br/>intake · PDF/Word/Excel · grounding · arithmetic · confidence]
        WF[workflow/<br/>facts · lifecycle]
        CT[controls/<br/>catalog · checks · duplicates]
        CL[classify/<br/>coding]
        AC[accounting/<br/>journal · posting · payments · reversals]
        RP[reporting/<br/>statements · aging · reconciliations]
        AS[assistant/<br/>corpus · index · tools · safety · service]
        SEC[security/<br/>spend guard · limits]
        PR[providers/<br/>OpenAI Responses · embeddings · pricing]
        DB[(db/<br/>schema.sql · seed · workspace)]
    end
    S --> SV
    SV --> EX --> PR
    SV --> WF --> CT & CL & AC
    SV --> RP
    S --> AS --> PR
    PR --> SEC
    WF & AC & RP & AS --> DB
```

- **Pages hold no business logic.** Every page calls `services.Session` (actions) or the read-only queries in
  `apfi.ui_support.queries` and `apfi.reporting`. The CLI uses the same facade.
- **One private ledger per visitor, empty at the start.** `Session.start` copies a seeded SQLite template into
  `<temp>/apfi-sessions/<random id>/`; the id is 32 random hex characters and is never taken from user input. The
  application's template holds reference data only (company, chart of accounts, vendors, purchase orders and their
  receipts, contracts, approval matrix, periods), so a session has no invoices, entries or balances until the
  visitor posts something. The template with a full synthetic year of history (`history=True`) is a test fixture.
  A workspace unused for the configured time (120 minutes) is removed by a sweep that runs when a new session
  starts; a closed tab does not delete it at once.
- **Writes are transactions, reads are read-only.** Each action opens its own connection and runs one lifecycle
  transaction. Reports, pages and the assistant read through a `mode=ro` connection with `query_only` on.
- **The database is the last line of defence.** Triggers enforce the accounting and workflow invariants
  (see [ACCOUNTING.md](ACCOUNTING.md) and [DATA_MODEL.md](DATA_MODEL.md)).

## Layers

| Layer | Package | Responsibility |
|---|---|---|
| Presentation | `app/`, `streamlit_app.py` | Four pages (Dashboard: the session's financial overview from the same report functions; Upload Invoices; Invoice Records; Accounting & Reports); `invoice.py` (one invoice view and its permitted actions); `plain.py` (plain-English check titles); `batches.py` (the session's batch history, kept in the browser session); `chat.py` (the floating AP Assistant); the simulated role behind each action; error boundary |
| Application facade | `apfi.services` | `Environment` (shared, read-only: settings, policy, recorded extractions, template) and `Session` (one visitor) |
| Extraction | `apfi.extract`, `apfi.providers` | Safe intake, document text with positions, the model call, deterministic verification, caches |
| Decisions | `apfi.workflow`, `apfi.controls`, `apfi.classify` | Facts from printed strings, the 19 controls, duplicate detection, coding, the lifecycle state machine |
| Accounting | `apfi.accounting`, `apfi.reporting` | Journal entries, posting, payments, reversals; statements, aging, reconciliations, drill-down |
| Assistant | `apfi.assistant` | Corpus and hybrid retrieval, read-only ledger tools, refusal screen, one structured model call or an offline answer |
| Safeguards | `apfi.security`, `apfi.db` | Spending guard, session limits and rate limiter; schema with triggers; workspaces |

## Request flow: processing an upload

```mermaid
sequenceDiagram
    actor U as Visitor
    participant P as Upload Invoices page
    participant S as Session
    participant E as extract
    participant G as GuardChain (daily + session caps)
    participant M as OpenAI Responses
    participant L as lifecycle (one transaction)
    U->>P: upload files
    P->>P: per-session limits, per-minute limiter
    P->>S: process_files(files, allow_api, guard)
    S->>E: intake: size, type, magic bytes, macros, encryption, page limit, text layer
    E->>E: cache lookup (recorded, then session)
    E->>G: reserve worst-case cost
    G-->>E: reservation or refusal
    E->>M: structured extraction (store=false)
    M-->>E: printed facts (JSON schema)
    E->>G: settle actual cost (rounded up)
    E->>E: grounding, arithmetic, confidence
    S->>L: register, validate (19 controls), code, draft entry, holds, route
    L-->>P: status per document
```

A document whose extraction needs a paid call that was not allowed (no key, cap reached, not authorized) is not
registered at all, so no half-processed record remains.

## Technology

Python 3.12, Streamlit 1.67, SQLite (standard library, parameterized SQL), Pydantic 2, OpenAI Python SDK
(Responses API, strict JSON schema), PyMuPDF (PDF text and rendering, behind one adapter module), openpyxl and the
standard library for Word/Excel reading, NumPy for the vector index, Altair for charts. No ORM, web framework or
vector database: every query is visible and the whole system runs in one process.
