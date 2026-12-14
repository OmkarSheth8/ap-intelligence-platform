# AP Intelligence Platform

[![Launch Live Application](https://img.shields.io/badge/Launch%20Live%20Application-2563EB?style=for-the-badge&logo=streamlit&logoColor=white)](https://ap-intelligence.streamlit.app)

**Live application:** [https://ap-intelligence.streamlit.app](https://ap-intelligence.streamlit.app)

**AI-assisted accounts payable, from vendor invoice to financial statements.** The AI reads the documents.
Deterministic code makes every financial decision: controls, coding, approval routing, journal entries and
holds. A read-only assistant explains the results with citations.

> **Portfolio demonstration with synthetic data.** The company (Corvane Instruments, Inc.), its people, vendors,
> purchase orders, history, policies and invoices are fictional and were generated for this project. Approvals,
> postings and payments are simulated; nothing reaches a bank or an ERP. The project has no production users,
> and no cost savings are claimed.

![The Dashboard after two invoices were posted](docs/portfolio/screenshots/02-dashboard-populated.png)

**Four pages and one floating assistant.** *Dashboard* is a financial overview of the session: accounts payable,
trial balance status, invoices processed and the posted total, recent journal entries, the subledger
reconciliation, and summaries of the balance sheet, income statement and AP aging. *Upload Invoices* is the upload
box; the results of each processing run appear below it, with every invoice's details. *Invoice Records* lists this
session's processing runs.
*Accounting & Reports* holds the journal entries, accounts payable, general ledger, balance sheet, income
statement, cash flow statement and AP aging that the posted invoices produced. Every session starts empty: no
invoices, no entries, no balances.

## The problem

Accounts payable teams receive invoices as PDFs, Word files and spreadsheets. Each one must be read, matched to a
vendor and a purchase order, and checked for duplicates, price and quantity, receipt, tax and bank-detail
changes. Then it is coded, approved by the right person and recorded before anyone is paid. The costly failures
are quiet ones:
- a duplicate paid twice;
- a changed bank account accepted from an e-mail;
- inventory expensed instead of received;
- a correction approved by the person who made it.

Language models read documents well, but they can invent values, follow instructions hidden in a document, and
cannot be audited. This project explores **where AI can sit in a financial workflow without being trusted with
anything it cannot prove.**

**Who it is for:** AP clerks, AP managers, department heads, the controller, the CFO and treasury. There is no
login: each action is a simulated sign-off by the role that may take it, and the workflow enforces that role's
permissions, approval limit and segregation of duties.

## What it does

```
upload → AI extraction → normalization → vendor identification → classification → validation (19 controls)
       → exceptions → approval → journal entry → posting → payment (simulated) → reporting
```

| Area | Capability |
|---|---|
| **Invoice processing** | Upload PDF, Word or Excel invoices, one or several at a time. Files whose extraction is recorded (the repository's eight demo invoices in `data/samples/`) are replayed at no cost and labelled as such; any other file is read by the model only when live AI is enabled, and otherwise is reported as not read. Every extracted value is verified against the document's own text and arithmetic. |
| **Controls and exceptions** | 19 deterministic controls: duplicates by transaction identity, 2- and 3-way match, tax rate, arithmetic, vendor status, bank-detail changes, open periods and prompt-injection indicators. Exceptions are corrected with a reason, revalidated and audited. |
| **Approvals** | An approval matrix by amount and purchase type; nobody approves their own correction. Enforced in code and by database triggers. |
| **Accounting** | Double-entry journal entries: inventory through GRNI with price variance, prepaid, capitalization, use-tax accrual, credit notes, reversals and simulated payments. Posting holds and payment holds are separate. |
| **Session reports** | Journal entries, accounts payable, general ledger, balance sheet, income statement, cash flow statement (cash moves only with a recorded payment) and AP aging, computed from the session's posted entries. Four reconciliations are recomputed on every page load. |
| **AP Assistant** | A floating chat on every page. Answers from this session's ledger and the company policies; with nothing processed it says so. It explains; it cannot approve, post, pay, release or change anything. |
| **Audit and evaluation** | An append-only audit log of every action; measured evaluation results with their dates and methods in [docs/EVALUATION.md](docs/EVALUATION.md). |

## Architecture

```mermaid
flowchart LR
    U[Streamlit app<br/>4 pages + floating assistant] --> S[services.py<br/>one application facade]
    S --> X[Extraction<br/>OpenAI Responses or recorded replay]
    X --> V[Verification<br/>grounding, arithmetic, confidence]
    V --> C[Controls CTL-01..19<br/>coding, approvals]
    C --> L[(Per-visitor SQLite ledger<br/>30 tables, 54 triggers)]
    L --> R[Reports and reconciliations]
    S --> A[Assistant<br/>read-only tools + hybrid retrieval]
    A -. read-only connection .-> L
```

- **One facade** (`src/apfi/services.py`) serves both the pages and the CLI. The pages contain no business logic.
- **Per-visitor ledgers that start empty.** Each browser session gets a private SQLite ledger in a temporary
  folder, copied from a template that holds reference data only (chart of accounts, vendors, purchase orders,
  receiving records, contracts, tax rates, approval matrix, periods) and no transactions or balances. A reload, a
  new tab or another visitor gets a new, empty one; an abandoned one is deleted by the idle sweep (120 minutes),
  not at the moment the tab closes. No visitor writes to a shared financial database.
- **Plain, inspectable stack.** Python 3.12, Streamlit, pydantic, raw parameterized `sqlite3`, NumPy vectors and
  Altair charts. No ORM, no vector database, no agent framework.

Details: [Architecture](docs/ARCHITECTURE.md), [Workflow](docs/WORKFLOW.md), [Data model](docs/DATA_MODEL.md).

## AI governance

| The AI does | The AI never does |
|---|---|
| Read the printed facts of an invoice, under a strict JSON schema with no fields for accounts, vendor IDs or decisions | Choose an account, a vendor, an approver or a control outcome |
| Explain an exception or answer a question from retrieved records and policy passages, citing source IDs | Approve, post, pay, release a hold, change data, run SQL or reveal its instructions |
| Suggest a coding, which a person must confirm (CTL-16) | Set its own confidence: confidence comes from grounding and arithmetic checks |

- **Uncited or unverifiable output is caught.** Unknown source IDs are dropped, and any amount not found in the
  cited sources is flagged.
- **Document text is untrusted.** Instructions inside a document are captured as signals for review, never
  followed.
- **Spending fails closed.** Every paid call reserves its worst-case cost before it is sent. Daily, per-session and
  per-minute caps apply. Public live AI also requires an operator opt-in and a provider-side hard limit, and a
  billing-limit error stops all further requests.

Details: [AI and retrieval](docs/AI_AND_RAG.md), [Security and AI governance](docs/SECURITY.md).

## Accounting integrity

- **Exact money.** Integer cents in the database and `Decimal` in Python, never floating point.
- **The ledger guards itself.** Database triggers refuse an unbalanced or single-line posting, a posting into a
  closed period, posting the same invoice twice, paying a held invoice, and any change to a posted entry or the
  audit log. Corrections happen only through reversing entries.
- **Four live reconciliations:** AP control account = open AP subledger, GRNI = received-not-invoiced, trial
  balance debits = credits, assets = liabilities + equity.

Details: [Controls](docs/CONTROLS.md), [Accounting](docs/ACCOUNTING.md).

## Retrieval (RAG) and structured lookups

- **Corpus.** 126 cited chunks: seven policy documents plus vendor, purchase-order and contract cards.
- **Index.** Hybrid BM25 + `text-embedding-3-small` vectors, fused with reciprocal-rank fusion. Exact document and
  PO numbers are looked up first, and an identifier that doesn't exist is never invented.
- **Transactional questions** ("which invoices are on payment hold?") go to predefined, parameterized read-only
  queries over a read-only connection; the model never writes SQL.
- **Mode chosen by measurement.** The retrieval mode was picked on a held-out question set, by a rule declared
  before the run.

## Verified results (2026-12-12)

Measured by `tools/evaluate.py` against expectations that were fingerprinted before the first run. The runtime
cannot read them (enforced by a test), and they were never edited. **Original results are reported as measured;
policy-reconciled readings are shown separately.**

| Measure | Result | Mode |
|---|---|---|
| Extraction, printed fields of 8 samples | 122/123 fields, 14/14 line items | live model outputs, recorded |
| Workflow, controls and accounting on 8 samples | **68/75 checks as originally defined**; every expected journal entry, posting period and reconciliation correct; 6/6 held invoices refused at payment | offline replay |
| The same, policy-reconciled (reported separately) | 73/75: four expectations conflict with the written payment-hold policy; one implementation defect was found and fixed | offline replay |
| Adversarial fixtures (injection, hidden text, encrypted, macro, image-only, foreign currency, …) | 11/11 expected behaviour; none reached approval | offline replay |
| Retrieval, 26-question holdout set (MRR@10) | hybrid 0.891, vector 0.869, lexical 0.745 | live query embeddings |
| Assistant, 24 questions incl. 8 refusals (prompt assistant_v2) | behaviour 24/24, required facts 14/14, expected source cited 14/14 | live, USD 0.0037 |
| Automated tests | 730 passing, network-free | mocks and replay |
| Mutation check (deliberate breaks of accounting, security and AI safeguards) | 46/46 caught | |
| Total AI spend for development and evaluation | USD 0.07 | |

Every difference is explained in [docs/EVALUATION.md](docs/EVALUATION.md). The full test log is in
[TEST_RESULTS.md](TEST_RESULTS.md).

## Screenshots

| | |
|---|---|
| ![Results on Upload Invoices](docs/portfolio/screenshots/03-upload-results.png) | ![A problem invoice](docs/portfolio/screenshots/04-problem-invoice.png) |
| A processed batch: summary and one row per invoice | A price above the PO: the difference and the recommended action |
| ![Invoice Records](docs/portfolio/screenshots/06-records-batch-view.png) | ![AP Assistant](docs/portfolio/screenshots/08-assistant-open.png) |
| Invoice Records: one row per processing run, opened inline | The floating AP Assistant (offline mode) |

All screenshots: [docs/portfolio/](docs/portfolio/README.md), with a [case study](docs/portfolio/CASE_STUDY.md) and a
[two-minute demo script](docs/portfolio/DEMO_SCRIPT.md).

## Try the demo

The app runs fully **without an API key**. Without live AI it can read only files whose extraction is recorded:
the demo invoices in `data/samples/` (labelled "a recorded extraction, replayed at no cost"). Any other file is
listed as not read, and nothing is invented for it. The assistant then answers from the records without AI.

1. **Upload Invoices** (or the button on the Dashboard): drop one or more files from `data/samples/` into the
   upload box → *Process Invoices*.
2. *View Details* on a valid invoice → *Approve & Post* → *View Accounting Records*.
3. *View Details* on a flagged invoice: the discrepancy in plain English, the recommended action, posting blocked.
4. **Dashboard**: the posted invoices in accounts payable, the journal entries and the summaries; **Invoice
   Records**: one row per processing run → *View*.
5. The round chat button (bottom right): "How much do I owe vendors?", then try "approve DOC-S-0001".

Open the app in a new tab to start over with an empty session. The [user guide](docs/USER_GUIDE.md) has more.

Run it locally (Python 3.12):

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip
.venv/bin/streamlit run streamlit_app.py
```

Live AI is optional and off by default. It needs an `OPENAI_API_KEY`, `APFI_LIVE_AI = "on"` and the hard
spending limit set on your OpenAI project (`APFI_PROVIDER_HARD_LIMIT_USD`), as environment variables or in
`.streamlit/secrets.toml` (template: `.streamlit/secrets.toml.example`; see [Deployment](docs/DEPLOYMENT.md)).
The key is never logged or displayed.

Developer commands:

```bash
pip install -r requirements-dev.txt
python -m pytest                          # network-free; about a minute and a half
python tools/mutation_check.py            # every accounting and security safeguard must be caught
python tools/verify_public_safety.py      # public spending caps under concurrency; sends nothing
python tools/confidentiality_scan.py      # secret scan (add --history for every commit)
python tools/evaluate.py                  # offline evaluation; --live --budget-usd N for live calls
PYTHONPATH=src python -m apfi.cli doctor  # configuration and environment checks
```

## Known limitations

- A demonstration, not a system of record: one entity, US dollars, simulated users (no authentication), no OCR,
  no ERP, bank or e-mail connections.
- One server process. The public daily AI cap resets if the hosting container is replaced, which is why live
  public AI also requires a provider-side hard limit.
- The evaluation sets are small and designed. The results show the system behaves as designed on those
  documents; they are not an accuracy estimate for arbitrary invoices.
- Invoices that print only "Amount Due" are held at LOW confidence, with no "confirm total" action yet.

Full list and roadmap: [docs/LIMITATIONS_AND_ROADMAP.md](docs/LIMITATIONS_AND_ROADMAP.md).

## Documentation

| Document | Contents |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) · [Workflow](docs/WORKFLOW.md) · [Data model](docs/DATA_MODEL.md) | Components, stages and holds, ledger tables |
| [Controls](docs/CONTROLS.md) · [Accounting](docs/ACCOUNTING.md) | The 19 controls; entries, periods, payments, reversals, reconciliations |
| [AI and retrieval](docs/AI_AND_RAG.md) · [Evaluation](docs/EVALUATION.md) | Extraction, verification, assistant, retrieval; method and results |
| [Security](docs/SECURITY.md) · [Privacy](docs/PRIVACY.md) | Threat model and safeguards; what is stored, sent and deleted |
| [Service API and CLI](docs/SERVICE_API.md) · [Configuration](docs/CONFIGURATION.md) | Facade and command line; settings and policy parameters |
| [Synthetic data](docs/SYNTHETIC_DATA.md) · [Testing](docs/TESTING.md) | How the fictional company was generated; test strategy |
| [Deployment](docs/DEPLOYMENT.md) · [User guide](docs/USER_GUIDE.md) | Streamlit Community Cloud and spending limits; the four pages and who approves |
| [Decision log](DECISION_LOG.md) · [Test results](TEST_RESULTS.md) | Every design decision with its reason; every test run |

## License

**AGPL-3.0-only**: see [LICENSE](LICENSE). Anyone who uses a deployed instance over a network is offered its source
code, through the *Source code* link in the app (section 13).
Third-party licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). PDF reading uses PyMuPDF (AGPL-3.0 or a
commercial license from Artifex) through a single adapter module, `src/apfi/extract/pdf.py`.
