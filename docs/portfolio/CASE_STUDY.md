# Case study: AI-assisted accounts payable, from invoice to financial statements

A portfolio project, built and measured by one developer. It runs on a fictional company (Corvane Instruments,
Inc.) with synthetic data. It has no production users, customers or deployment history, and it makes no claim of
financial savings. Every figure below was measured in this repository; reproduction steps are linked.

## The problem

Accounts payable teams receive vendor invoices as PDFs, Word files and spreadsheets. Each must be read, matched
to a vendor and a purchase order, checked (duplicates, prices, receipts, tax, bank-detail changes), coded to the
right account, approved by the right person and recorded, before anyone is paid. The common failures are
expensive and quiet: a duplicate paid twice, a changed bank account accepted from an e-mail, inventory expensed
instead of received, an approval granted by the person who made the correction.

Language models read documents well, but they invent values, follow instructions hidden in documents and cannot
be audited. The design question was therefore: **where may an AI model sit in a financial workflow without being
trusted with anything it cannot prove?**

## Users (simulated)

Six simulated roles: AP Clerk, AP Manager, Department Head, Controller, CFO, Treasury. Each has permissions and
an approval limit. Each action in the app is a simulated sign-off by the role that may take it (the approver
comes from the approval matrix, and someone else posts), and the workflow enforces the permission, the limit and
segregation of duties: a correction cannot be approved by its author. There is no real authentication. That is a
stated limitation, not an oversight.

## Workflow

upload → AI extraction → normalization → vendor identification → classification → validation (19 controls) →
exceptions → approval → journal entry → posting → payment → reporting.

Each stage is a recorded status event. Posting holds and payment holds are separate. An invoice can be posted
and still held from payment, for example until Treasury verifies a bank-detail change by call-back.

## Architecture

- **One application facade** (`services.py`) is used by both the Streamlit pages and the CLI. The pages contain
  no business logic.
- **Per-visitor SQLite workspaces** are copied from a seeded template. Each visitor has private books, a reset
  button and a sweep after 120 idle minutes. No visitor ever writes to a shared financial database.
- **Ledger rules inside the database.** 30 tables and 54 triggers refuse an unbalanced or single-line posting, a
  posting to a closed period, any edit to a posted entry and a second posting of the same invoice. Corrections
  happen only through reversing entries. Money is integer cents in the database and `Decimal` in Python, never
  float.
- **No framework for show.** Raw `sqlite3` with parameterized SQL, a NumPy vector index, Altair charts and
  pydantic schemas.

## Where the AI sits

| Task | AI | Deterministic code |
|---|---|---|
| Read the printed facts of an invoice | OpenAI Responses API, strict JSON schema, response storage off | Every value is grounded against the document's own text; arithmetic is checked in Decimal; confidence comes from those checks, never from the model |
| Decide controls, coding, approver, journal entry | Never | 19 controls, coding guide, approval matrix and accounting rules from configuration, each traced to a policy section |
| Explain an exception, answer a question | Reads retrieved records and policy passages; answers as strict JSON with source IDs | Uncited sources dropped; any amount not found in the sources flagged; action requests refused before any model call |

The extraction schema holds printed facts only: it has no field for an account, a vendor ID or a decision.
Instructions found inside documents are captured as signals, flagged for review and never followed.

## Retrieval and structured lookups

- **Corpus.** 126 chunks with citations: seven policy documents, split at numbered paragraphs, plus vendor,
  purchase-order and contract cards generated from the master data.
- **Index.** Hybrid BM25 + embeddings (`text-embedding-3-small`, 512 dimensions) with reciprocal-rank fusion.
  Exact document and PO numbers named in a question are looked up first, and an identifier that does not exist is
  never invented.
- **Transactional questions** ("which invoices are on payment hold?") are answered by predefined, parameterized
  read-only tools over a read-only SQLite connection. The model never writes SQL.
- **Offline mode.** Without a key, or after a cap is reached, the same tools and lexical retrieval answer from
  the records, with the same sources.

## Controls and accounting integrity

- **Controls.** Mandatory fields; extraction confidence; vendor status; remit and bank details against the
  master (payment only); duplicates by transaction identity, not file hash; arithmetic; tax rate; PO existence;
  price and quantity tolerance; goods receipt (3-way match); PO balance; non-PO eligibility; approval routing;
  open period; coding confidence; suspicious indicators; currency; terms.
- **Treatments.** Expense; inventory through GRNI with purchase-price variance; capitalization; prepaid for
  multi-month services; use-tax accrual; credit notes; simulated payments; reversals.
- **Reconciliations, recomputed on every page load and tested.** AP control account = open AP subledger; GRNI =
  received-not-invoiced; trial balance debits = credits; assets = liabilities + equity.

## Testing and measured results (2026-12-12)

| Measure | Result |
|---|---|
| Automated tests (network-free; the AI is mocked or replayed) | 664 passing |
| Mutation check: deliberate breaks of accounting, security and AI safeguards | 46/46 caught |
| Extraction, printed fields of 8 samples (recorded live model output) | 122/123 fields; the one difference is a verbatim "CC-300 Legal" for "CC-300", with no downstream effect |
| Workflow, controls and accounting, 8 samples | 68/75 checks as originally defined. The 7 differences were investigated: 1 implementation defect fixed, 4 expectations that conflict with the written policy, 2 ambiguities kept and documented. The policy-reconciled view is 73/75, reported separately. |
| Adversarial fixtures (injection, hidden text, encrypted, macro, image-only, foreign currency, …) | 11/11 expected behaviour; none reached approval |
| Retrieval, holdout set of 26 questions (MRR@10) | lexical 0.745, vector 0.869, hybrid 0.891 |
| Assistant, 24 questions (live, prompt v2) | behaviour 24/24, facts 14/14, expected source 14/14 |
| Total AI spend for development and evaluation | USD 0.07 of an authorized USD 3.00 |

The evaluation answers live in `evaluation/`, which the runtime cannot read (enforced by a test). Expectations
were fingerprinted before any measurement and never edited afterwards; the first results are preserved byte for
byte. Full detail: [EVALUATION.md](../EVALUATION.md), [TEST_RESULTS.md](../../TEST_RESULTS.md).

## Security and governance

- **Spend.** Every paid call first reserves its worst-case cost under a database lock, then settles the actual
  cost, rounded up. Daily (all visitors), per-session and per-minute caps apply. Public live AI needs an explicit
  operator opt-in and a provider-side hard limit. A provider billing-limit error stops all further requests.
- **Uploads.** Extension and magic-byte checks; size, page and batch limits. Encrypted, macro-enabled and
  active-content files are refused. Office files are read without running anything.
- **Output.** Links and images in model output and document text are neutralized before rendering.
- **Secrets.** The key comes from Streamlit secrets or the environment, and only its presence is ever shown.
- **Confidentiality.** A hashed-denylist scanner checks every file and the full Git history.

See [SECURITY.md](../SECURITY.md).

## Deployment

Designed for Streamlit Community Cloud: one process, no database server, free offline mode. Live AI is off until
the operator sets a provider-side hard limit and opts in. See [DEPLOYMENT.md](../DEPLOYMENT.md). At the time of
writing, the app has been run and browser-tested locally only.

## Limitations

A demonstration, not a system of record: one entity, US dollars, simulated users, no OCR, no ERP or bank
connections, one server process. The evaluation sets are small and designed, so the results show the system
behaves as designed on those documents; they are not an accuracy estimate for arbitrary invoices. See
[LIMITATIONS_AND_ROADMAP.md](../LIMITATIONS_AND_ROADMAP.md).
