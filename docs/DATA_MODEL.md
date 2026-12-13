# Data model

One SQLite database per visitor session (`src/apfi/db/schema.sql`): 30 tables and 54 triggers. Money is stored as
integer cents; dates as ISO text. The diagram shows the main relationships; reference, audit and AI tables follow.

```mermaid
erDiagram
    vendors ||--o{ purchase_orders : "issued to"
    vendors ||--o{ invoices : bills
    vendors ||--o{ vendor_changes : "bank / status changes"
    purchase_orders ||--o{ po_lines : contains
    po_lines ||--o{ goods_receipts : "received (Dr inventory, Cr GRNI)"
    contracts }o--|| vendors : "with"
    invoices ||--o{ invoice_lines : contains
    invoices ||--o{ extractions : "read by"
    invoices ||--o{ validation_runs : validated
    validation_runs ||--o{ control_results : produces
    invoices ||--o{ holds : "posting / payment"
    invoices ||--o{ corrections : corrected
    invoices ||--o{ approvals : approved
    invoices ||--o| journal_entries : "posts as"
    journal_entries ||--|{ journal_lines : "debits = credits"
    journal_entries ||--o| journal_entries : reverses
    journal_lines }o--|| accounts : "account"
    journal_lines }o--o| departments : "department"
    journal_entries }o--|| periods : "in period"
    payments ||--|{ payment_allocations : allocates
    invoices ||--o| payment_allocations : "paid once"
    personas ||--o{ approvals : "role"
    approval_matrix }o--|| personas : "role"
```

## Tables

| Group | Tables | Notes |
|---|---|---|
| Master data | `accounts` (44), `departments` (9), `vendors` (20), `purchase_orders` (61), `po_lines` (116), `goods_receipts` (116), `contracts` (8), `tax_jurisdictions` (2), `periods` (12), `personas` (6), `approval_matrix` (5) | Seeded from `data/company/`; never deleted; personas and the matrix never change |
| Documents | `invoices`, `invoice_lines`, `invoice_status_transitions` | Statuses follow the transition table; history invoices (203) are seeded in the history fixture only (DEC-055) |
| AI and verification | `extractions`, `llm_calls` | The raw extraction record and its verification; every live call with tokens, latency and cost |
| Controls and workflow | `validation_runs`, `control_results`, `holds`, `corrections`, `approvals`, `coding_suggestions`, `vendor_changes`, `period_events` | Append-only history; a correction or revalidation is a new run, never an edit |
| Ledger | `journal_entries`, `journal_lines`, `payments`, `payment_allocations` | The history fixture seeds 563 entries (opening balances, monthly summaries, detailed AP history) and 193 payments; the application's sessions start with none (DEC-055) |
| Audit | `audit_log`, `meta` | Every action with actor role, simulated name, entity and detail |

Every list above is enforced, not just conventional: see the invariants in [ACCOUNTING.md](ACCOUNTING.md).

## Portability

The schema uses standard SQL types, integer cents and explicit foreign keys. A move to PostgreSQL (one schema per
tenant or row-level security, with pgvector for retrieval) is a roadmap item; triggers would be ported as
PL/pgSQL functions.
